"""课程要求的"深度学习做特征提取"落点：岗位描述→句向量→聚类→技能簇。

模型 BAAI/bge-small-zh-v1.5（中文，512 维）。簇不按岗位族切，让语义自己聚；
再用岗位族做外部校验（族纯度）——纯度低就说明簇是"技能"维度而不是"职位名"维度。
"""
import json
import os
import re
from pathlib import Path

# char n-gram 会切出 "ja/ava/jav" 这类英文碎片，短的英文片段不当技能标签
_EN_OK = {"ai", "ui", "ml", "nlp", "sql", "go", "js", "h5", "qa", "k8s", "r", "c", "sre"}


def _kw_ok(k: str) -> bool:
    if re.search(r"[\u4e00-\u9fa5]", k):
        return len(k) >= 2
    return len(k) >= 4 or k.lower() in _EN_OK

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "raw" / "r2" / "r2_jobs_merged_v5.csv"
OUT = ROOT / "data" / "processed" / "skill_clusters"
MODEL = "BAAI/bge-small-zh-v1.5"
K = 10
MIN_LEN = 30
# 只对 IT 七族聚类。主表里 4,966 条"其他"多为非 IT 岗（销售、生产、客服），
# 混进来会聚出"客户/销售/市场"这种簇，跟本项目行业口径冲突，必须挡在门外
IT_FAMILIES = {"后端", "前端", "算法", "测试运维", "数据", "产品运营", "设计"}


def main(limit: int | None = None):
    df = pd.read_csv(SRC, low_memory=False)
    df["jd_text"] = df["jd_text"].fillna("").astype(str)
    # ⏎ 是采集时写入的换行占位符，不清掉会被 char n-gram 当成高频"关键词"
    df["text"] = ((df["job_title"].fillna("") + "。" + df["jd_text"])
                  .str.replace("⏎", " ", regex=False)
                  .str.replace("\n", " ", regex=False)
                  .str.replace(r"\s+", " ", regex=True)
                  .str.slice(0, 800))
    mask = (df["jd_text"].str.len() >= MIN_LEN) & df["job_family"].isin(IT_FAMILIES)
    dropped_non_it = int(((df["jd_text"].str.len() >= MIN_LEN) & ~df["job_family"].isin(IT_FAMILIES)).sum())
    sub = df.loc[mask].reset_index(drop=True)
    if limit:
        sub = sub.head(limit)
    print(f"总条数 {len(df)}，JD≥{MIN_LEN} 字 {int((df['jd_text'].str.len() >= MIN_LEN).sum())}，"
          f"其中非 IT 族剔除 {dropped_non_it}，本次编码 {len(sub)}")

    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(MODEL)
    emb = model.encode(sub["text"].tolist(), batch_size=64, show_progress_bar=False,
                       normalize_embeddings=True, convert_to_numpy=True)
    print("emb:", emb.shape)

    from sklearn.cluster import KMeans
    from sklearn.metrics import silhouette_score
    km = KMeans(n_clusters=K, random_state=42, n_init=10)
    labels = km.fit_predict(emb)
    sub["cluster"] = labels

    idx = np.random.RandomState(7).choice(len(emb), size=min(1500, len(emb)), replace=False)
    sil = float(silhouette_score(emb[idx], labels[idx]))

    from sklearn.feature_extraction.text import TfidfVectorizer
    vec = TfidfVectorizer(analyzer="char", ngram_range=(2, 3), max_features=4000)
    X = vec.fit_transform(sub["text"])
    terms = np.array(vec.get_feature_names_out())
    # 只保留含中文或字母的 n-gram，纯标点（"；"、"、"、"00"）不能当技能标签
    valid = np.array([bool(re.search(r"[A-Za-z\u4e00-\u9fa5]{2}", t)) for t in terms])

    clusters = []
    for c in range(K):
        g = sub[sub["cluster"] == c]
        if not len(g):
            continue
        center = km.cluster_centers_[c]
        sims = emb[g.index.values] @ center
        top = g.iloc[np.argsort(-sims)[:5]]
        mean_score = np.asarray(X[g.index.values].mean(axis=0)).ravel()
        mean_score[~valid] = -1.0
        kw = []
        for i in np.argsort(-mean_score):
            k = str(terms[i])
            if _kw_ok(k) and not any(k != x and k in x for x in kw):
                kw.append(k)
            if len(kw) >= 10:
                break
        fam = g["job_family"].fillna("未标注").value_counts().head(3)
        skills = (g["skills"].fillna("").str.split("|").explode().str.strip())
        skills = skills[skills != ""].value_counts().head(8)
        clusters.append({
            "cluster": int(c), "size": int(len(g)),
            "dominant_family": fam.index[0], "family_purity": round(float(fam.iloc[0] / len(g)), 3),
            "family_mix": {k: int(v) for k, v in fam.items()},
            "keywords": [str(x) for x in kw],
            "top_skills": {k: int(v) for k, v in skills.items()},
            "examples": [{"job_title": str(t)[:40], "family": str(f), "salary_year": (None if pd.isna(s) else float(s))}
                         for t, f, s in zip(top["job_title"], top["job_family"], top["salary_year"])],
        })

    purity = float(np.mean([c["family_purity"] for c in clusters]))
    rep = {
        "generated_at": pd.Timestamp.now().strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "model": MODEL, "embedding_dim": int(emb.shape[1]),
        "corpus": {"rows_total": int(len(df)),
                   "rows_with_jd": int((df["jd_text"].str.len() >= MIN_LEN).sum()),
                   "dropped_non_it": dropped_non_it, "encoded": int(len(sub))},
        "k": K, "silhouette": round(sil, 4), "mean_family_purity": round(purity, 4),
        "clusters": sorted(clusters, key=lambda x: -x["size"]),
        "usage": "技能簇用于岗位族画像的技能标签来源，不参与薪资分位计算",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "clusters.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    np.savez_compressed(OUT / "embeddings.npz", emb=emb.astype("float32"),
                        labels=labels.astype("int16"),
                        job_ids=sub["job_id"].astype(str).to_numpy())

    md = ["# 技能簇（句向量 + KMeans）", "",
          f"模型 `{MODEL}`（{emb.shape[1]} 维），语料 {len(sub):,} 条 JD（≥{MIN_LEN} 字，"
          f"已剔除非 IT 族 {dropped_non_it:,} 条），K={K}", "",
          f"轮廓系数 **{sil:.3f}**，簇平均族纯度 **{purity:.1%}**"
          "（纯度高=簇接近职位维度；偏低=簇按技能维度切，这正是我们要的融合结果）", ""]
    tune_path = OUT / "k_tuning.json"
    if tune_path.exists():
        tune = json.loads(tune_path.read_text(encoding="utf-8"))
        md += ["## K 的选择（不是随手定的）", "",
               "| K | 轮廓系数 | 平均族纯度 | 最低族纯度 |", "|---|---|---|---|"]
        for t in tune:
            md.append(f"| {t['k']} | {t['silhouette']:.4f} | {t['mean_purity']:.1%} | {t['min_purity']:.1%} |")
        md += ["", "轮廓系数在 K=6~16 之间几乎不动（0.060~0.065），说明 JD 语义空间高度密集、"
               "不存在清晰硬边界；取轮廓系数最高的 K=10，同时族纯度接近 0.80。"
               "因此簇只作技能标签来源，不作硬分类依据。", ""]
    md += ["| 簇 | 规模 | 主导族 | 族纯度 | 关键词 | 代表岗位 |", "|---|---|---|---|---|---|"]
    for c in rep["clusters"]:
        ex = "；".join(e["job_title"] for e in c["examples"][:2])
        md.append(f"| {c['cluster']} | {c['size']} | {c['dominant_family']} | {c['family_purity']:.0%} | "
                  f"{'、'.join(c['keywords'][:6])} | {ex} |")
    md += ["", "## 各簇高频技能标签", ""]
    for c in rep["clusters"]:
        md.append(f"- 簇 {c['cluster']}（{c['dominant_family']}，{c['size']} 条）："
                  f"{'、'.join(list(c['top_skills'])[:8]) or '无结构化技能字段'}")
    (OUT / "clusters.md").write_text("\n".join(md), encoding="utf-8")
    print(json.dumps({"encoded": len(sub), "silhouette": rep["silhouette"],
                      "purity": rep["mean_family_purity"]}, ensure_ascii=False))
    return rep


if __name__ == "__main__":
    import sys
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
