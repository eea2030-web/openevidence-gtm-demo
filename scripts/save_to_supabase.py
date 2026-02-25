"""
save_to_supabase.py
-------------------
Clusters questions from data/signals.csv and upserts them into Supabase.
Run from the repo root:  python scripts/save_to_supabase.py
"""
import os
from urllib.parse import quote_plus

import pandas as pd
from dotenv import load_dotenv
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer
from sqlalchemy import create_engine, text

load_dotenv(".env1")

host = os.getenv("SUPABASE_DB_HOST")
port = os.getenv("SUPABASE_DB_PORT", "5432")
db   = os.getenv("SUPABASE_DB_NAME", "postgres")
user = os.getenv("SUPABASE_DB_USER", "postgres")
pw   = os.getenv("SUPABASE_DB_PASSWORD")

if not all([host, user, pw, db]):
    raise RuntimeError("Missing one of SUPABASE_DB_HOST/USER/PASSWORD/NAME in .env1")

pw_enc = quote_plus(pw)
DATABASE_URL = f"postgresql+psycopg2://{user}:{pw_enc}@{host}:{port}/{db}?sslmode=require"
engine = create_engine(DATABASE_URL)

CSV_PATH = "data/signals.csv"


def embed_texts(texts):
    vec = TfidfVectorizer(
        lowercase=True,
        stop_words="english",
        ngram_range=(1, 2),
        max_features=3000,
    )
    return vec.fit_transform(texts).toarray()


def top_keywords(questions, topn=8):
    joined = " ".join(questions).lower()
    tokens = [t.strip(".,!?()[]:;\"'") for t in joined.split() if len(t) > 3]
    freq: dict[str, int] = {}
    for t in tokens:
        freq[t] = freq.get(t, 0) + 1
    return [w for w, _ in sorted(freq.items(), key=lambda x: -x[1])[:topn]]


def main():
    df = pd.read_csv(CSV_PATH).dropna(subset=["question_text"])
    df["specialty"] = df["specialty"].fillna("Unknown").astype(str)
    df["source"] = (
        df["source"].fillna("unknown").astype(str)
        if "source" in df.columns
        else "unknown"
    )

    texts = df["question_text"].astype(str).tolist()
    vectors = embed_texts(texts)

    k = min(5, len(df))
    model = KMeans(n_clusters=k, random_state=42, n_init="auto")
    df["cluster_id"] = model.fit_predict(vectors)

    print(f"Clustered {len(df)} questions into {k} clusters.")

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM oe_cluster_examples"))
        conn.execute(text("DELETE FROM oe_demand_clusters"))

    with engine.begin() as conn:
        for cid in sorted(df["cluster_id"].unique()):
            cluster_df = df[df["cluster_id"] == cid]
            kws   = top_keywords(cluster_df["question_text"].tolist(), topn=8)
            label = " / ".join(kws[:3]) if kws else "general clinical uncertainty"

            top_specialties = (
                cluster_df["specialty"]
                .value_counts()
                .head(5)
                .index
                .tolist()
            )

            res = conn.execute(
                text("""
                    INSERT INTO oe_demand_clusters
                        (specialty, cluster_label, keywords, n_questions)
                    VALUES
                        (:specialty, :cluster_label, :keywords, :n_questions)
                    RETURNING id
                """),
                {
                    "specialty":      ", ".join(top_specialties) if top_specialties else "Mixed",
                    "cluster_label":  label,
                    "keywords":       kws,
                    "n_questions":    int(len(cluster_df)),
                },
            )
            cluster_db_id = res.scalar()

            for _, row in cluster_df.head(6).iterrows():
                conn.execute(
                    text("""
                        INSERT INTO oe_cluster_examples
                            (cluster_id, question_text, source)
                        VALUES
                            (:cluster_id, :question_text, :source)
                    """),
                    {
                        "cluster_id":   cluster_db_id,
                        "question_text": str(row["question_text"]),
                        "source":        str(row["source"]),
                    },
                )

    print("Done — clusters and examples saved to Supabase.")


if __name__ == "__main__":
    main()
