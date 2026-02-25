import os
import sqlite3
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer

CSV_PATH = "data/signals.csv"
DB_PATH = "data/demandmap.db"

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
    words = [w.strip(".,!?()[]:;\"'") for w in text_all.split() if len(w) > 3]
    freq = {}
    for w in words:
        freq[w] = freq.get(w, 0) + 1
    top = sorted(freq.items(), key=lambda x: -x[1])[:8]
    keywords = [w for w, _ in top]
    label = " / ".join(keywords[:3]) if keywords else "general clinical uncertainty"
    return label, keywords

def init_db(conn: sqlite3.Connection):
    cur = conn.cursor()
    cur.execute("""
      create table if not exists clusters (
        id integer primary key autoincrement,
        cluster_label text,
        keywords text,
        n_questions integer,
        top_specialties text
      )
    """)
    cur.execute("""
      create table if not exists examples (
        id integer primary key autoincrement,
        cluster_id integer,
        question_text text,
        source text,
        specialty text,
        foreign key(cluster_id) references clusters(id)
      )
    """)
    conn.commit()

def main():
    os.makedirs("data", exist_ok=True)
    df = pd.read_csv(CSV_PATH).dropna(subset=["question_text"])
    df["specialty"] = df["specialty"].fillna("Unknown").astype(str) if "specialty" in df.columns else "Unknown"
    df["source"] = df["source"].fillna("unknown").astype(str) if "source" in df.columns else "unknown"

    texts = df["question_text"].astype(str).tolist()
    vectors = embed_texts(texts)

    k = min(5, len(df))
    model = KMeans(n_clusters=k, random_state=42, n_init="auto")
    df["cluster_id"] = model.fit_predict(vectors)

    conn = sqlite3.connect(DB_PATH)
    init_db(conn)
    cur = conn.cursor()

    # clear old
    cur.execute("delete from examples")
    cur.execute("delete from clusters")
    conn.commit()

    # store clusters
    cluster_id_map = {}
    for cid in sorted(df["cluster_id"].unique()):
        cdf = df[df["cluster_id"] == cid]
        sample_q = cdf["question_text"].head(6).tolist()
        label, keywords = label_cluster(sample_q)

        top_specialties = (
            cdf["specialty"].value_counts().head(5).index.tolist()
        )

        cur.execute(
            "insert into clusters (cluster_label, keywords, n_questions, top_specialties) values (?, ?, ?, ?)",
            (label, ",".join(keywords), int(len(cdf)), ",".join(top_specialties))
        )
        new_id = cur.lastrowid
        cluster_id_map[cid] = new_id

        for _, row in cdf.head(6).iterrows():
            cur.execute(
                "insert into examples (cluster_id, question_text, source, specialty) values (?, ?, ?, ?)",
                (new_id, str(row["question_text"]), str(row["source"]), str(row["specialty"]))
            )

    conn.commit()
    conn.close()

    print(f"Saved to SQLite: {DB_PATH}")
    print("Clusters:", len(cluster_id_map))

if __name__ == "__main__":
    main()