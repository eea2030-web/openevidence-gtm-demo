import os
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from urllib.parse import quote_plus

from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer

load_dotenv(".env1")

# ---- Build DATABASE_URL safely from components (avoids @ parsing issues) ----
host = os.getenv("SUPABASE_DB_HOST")
port = os.getenv("SUPABASE_DB_PORT", "5432")
db   = os.getenv("SUPABASE_DB_NAME", "postgres")
user = os.getenv("SUPABASE_DB_USER", "postgres")
pw   = os.getenv("SUPABASE_DB_PASSWORD")

if not all([host, user, pw, db]):
    raise RuntimeError("Missing one of SUPABASE_DB_HOST/USER/PASSWORD/NAME in .env1")

pw_enc = quote_plus(pw)  # encodes special chars safely
DATABASE_URL = f"postgresql+psycopg2://{user}:{pw_enc}@{host}:{port}/{db}?sslmode=require"
engine = create_engine(DATABASE_URL)

CSV_PATH = "data/signals.csv"

def embed_texts(texts):
    vec = TfidfVectorizer(
        lowercase=True,
        stop_words="english",
        ngram_range=(1, 2),
        max_features=3000
    )
    X = vec.fit_transform(texts)
    return X.toarray()

def label_cluster(sample_questions):
    text_all = " ".join(sample_questions).lower()
    words = [
        w.strip(".,!?()[]:;\"'")
        for w in text_all.split()
        if len(w) > 3
    ]
    freq = {}
    for w in words:
        freq[w] = freq.get(w, 0) + 1

    top_words = sorted(freq.items(), key=lambda x: -x[1])[:8]
    keywords = [w for w, _ in top_words]
    label = " / ".join(keywords[:3]) if keywords else "general clinical uncertainty"
    return label, keywords

def main():
    df = pd.read_csv(CSV_PATH).dropna(subset=["question_text"])
    df["specialty"] = df["specialty"].fillna("Unknown").astype(str)
    df["source"] = df["source"].fillna("unknown").astype(str) if "source" in df.columns else "unknown"

    texts = df["question_text"].astype(str).tolist()
    vectors = embed_texts(texts)

    k = min(5, len(df))
    model = KMeans(n_clusters=k, random_state=42, n_init="auto")
    df["cluster_id"] = model.fit_predict(vectors)

    # Optional: clear previous run so the dashboard stays clean
    with engine.begin() as conn:
        conn.execute(text("delete from oe_cluster_examples"))
        conn.execute(text("delete from oe_demand_clusters"))

    # Insert clusters + examples
    with engine.begin() as conn:
        for cid in sorted(df["cluster_id"].unique()):
            cluster_df = df[df["cluster_id"] == cid]
            sample_questions = cluster_df["question_text"].head(6).tolist()

            label, keywords = label_cluster(sample_questions)

            # specialty mix for GTM targeting
            top_specialties = (
                cluster_df["specialty"]
                .value_counts()
                .head(5)
                .index
                .tolist()
            )

            # Insert cluster row
            res = conn.execute(
                text("""
                    insert into oe_demand_clusters (specialty, cluster_label, keywords, n_questions)
                    values (:specialty, :cluster_label, :keywords, :n_questions)
                    returning id
                """),
                {
                    "specialty": ", ".join(top_specialties) if top_specialties else "Mixed",
                    "cluster_label": label,
                    "keywords": keywords,
                    "n_questions": int(len(cluster_df))
                }
            )
            cluster_db_id = res.scalar()

            # Insert example questions
            for _, row in cluster_df.head(6).iterrows():
                conn.execute(
                    text("""
                        insert into oe_cluster_examples (cluster_id, question_text, source)
                        values (:cluster_id, :question_text, :source)
                    """),
                    {
                        "cluster_id": cluster_db_id,
                        "question_text": str(row["question_text"]),
                        "source": str(row["source"])
                    }
                )

    print("Saved clusters + examples to Supabase.")

if __name__ == "__main__":
    main()