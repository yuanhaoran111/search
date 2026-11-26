import sys
from pathlib import Path

# 把本文件所在目录加入模块搜索路径：无论以何种工作目录启动（本地终端、
# Streamlit Cloud 等），都能 import 同目录下的 literature_search.py
sys.path.insert(0, str(Path(__file__).resolve().parent))

from datetime import datetime

import pandas as pd
import streamlit as st

from literature_search import (
    COVERAGE_WARNING,
    LOG_FILE,
    _has_chinese,
    _write_log,
    search_arxiv,
    search_crossref,
    search_openalex,
    search_pubmed,
    split_keywords,
)

st.set_page_config(
    page_title="透明可审计的学术文献聚合检索工具",
    page_icon=str(Path(__file__).resolve().parent / "app_icon.png"),
    layout="wide",
    initial_sidebar_state="expanded",
)
st.markdown("""
<style>
/* 隐藏 Streamlit 品牌元素：Deploy、主菜单、页眉、页脚 */
#MainMenu,
[data-testid="stMainMenu"],
[data-testid="stAppDeployButton"],
[data-testid="stHeader"],
footer,
[data-testid="stFooter"] {
    display: none !important;
}
/* 隐藏侧边栏折叠按钮，保持侧边栏常驻展开 */
[data-testid="stSidebarCollapsedControl"],
[data-testid="stSidebarCollapseButton"],
[data-testid="stSidebarHeader"] {
    display: none !important;
}
/* 页眉隐藏后收紧主区域顶部留白 */
[data-testid="stMainBlockContainer"] {
    padding-top: 2rem;
}
/* 美化中文覆盖率警告框（只样式化外层，内层还原避免双重边框） */
div[data-testid="stAlert"] {
    background: #fff8e6;
    border: 1px solid #ffe1a8;
    border-left: 5px solid #f5a623;
    border-radius: 10px;
    padding: 0.9rem 1.1rem;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.06);
}
div[data-testid="stAlert"] div[data-testid="stAlertContainer"] {
    background: transparent;
    border: none;
    box-shadow: none;
    padding: 0;
}
</style>
""", unsafe_allow_html=True)
st.title("透明可审计的学术文献聚合检索工具")

with st.sidebar:
    st.header("检索控制")
    query = st.text_input(
        "检索词",
        placeholder="如 machine learning, deep learning（多个词用逗号分隔）",
        help="支持中英文逗号分隔多个关键词，按 OR（任一命中）逻辑检索",
    )
    start = st.button("开始搜索", type="primary")
    st.caption(
        "支持一次输入多个关键词，用逗号分隔（中英文逗号均可），按 OR 逻辑检索——"
        "任一关键词命中即保留该文献。每个关键词按完整短语匹配，避免拆字误命中；"
        "结果聚合 OpenAlex、Crossref、PubMed 与 arXiv 四个学术数据库，按被引次数降序排列"
        "（PubMed 与 arXiv 不提供被引次数，记 0 排在后面）。"
        "关键词含中文时会提示数据库对中文文献覆盖有限。每次检索自动写入日志，"
        "可在页面底部下载，便于复核与审计。"
    )

if start:
    query = query.strip()
    keywords = split_keywords(query)
    if not keywords:
        st.warning("请输入检索词")
    else:
        # 拆分后的关键词里任意一个含中文，就触发覆盖率警告
        st.session_state.warning = (
            COVERAGE_WARNING if any(_has_chinese(k) for k in keywords) else None
        )
        with st.spinner("正在检索多源数据库..."):
            openalex_results = search_openalex(query)
            crossref_results = search_crossref(query)
            pubmed_results = search_pubmed(query)
            arxiv_results = search_arxiv(query)
        st.session_state.papers = (
            openalex_results + crossref_results + pubmed_results + arxiv_results
        )
        _write_log({
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "query": query,
            "keywords": keywords,
            "openalex_count": len(openalex_results),
            "crossref_count": len(crossref_results),
            "pubmed_count": len(pubmed_results),
            "arxiv_count": len(arxiv_results),
            "coverage_warning": st.session_state.warning,
        })

if "papers" in st.session_state:
    if st.session_state.get("warning"):
        st.warning(st.session_state.warning)
    papers = sorted(st.session_state.papers, key=lambda p: p["citations"], reverse=True)
    if papers:
        df = pd.DataFrame([
            {
                "标题": p["title"],
                "被引次数": p["citations"],
                "来源": p["source"],
                "原文链接": p.get("url"),
                "年份": p["year"],
                "作者": ", ".join(p["authors"]) or "未知",
            }
            for p in papers
        ])
        st.subheader(f"检索结果（共 {len(df)} 条，按被引次数降序）")
        st.dataframe(
            df,
            width="stretch",
            hide_index=True,
            column_config={
                "标题": st.column_config.TextColumn("标题", width="large"),
                "作者": st.column_config.TextColumn("作者", width="medium"),
                "年份": st.column_config.NumberColumn("年份", width="small", format="%d"),
                "被引次数": st.column_config.NumberColumn("被引次数", width="small"),
                "来源": st.column_config.TextColumn("来源", width="small"),
                "原文链接": st.column_config.LinkColumn("原文链接", display_text="打开原文", width="small"),
            },
        )

        st.subheader("摘要查看")
        idx = st.selectbox(
            "选择一篇文献查看摘要",
            options=range(len(papers)),
            format_func=lambda i: f"{papers[i]['title']}（{papers[i]['source']}）",
        )
        selected = papers[idx]
        if selected.get("abstract"):
            st.write(selected["abstract"])
        else:
            st.info("暂无摘要")
        if selected.get("pdf_url"):
            st.markdown(f"[PDF 直链]({selected['pdf_url']})")
    else:
        st.info("本次检索没有获得结果，请尝试更换关键词。")

st.divider()
if LOG_FILE.exists():
    st.download_button(
        "下载检索日志 search_log.json",
        data=LOG_FILE.read_bytes(),
        file_name="search_log.json",
        mime="application/json",
    )
else:
    st.caption("完成一次检索后，可在此下载检索日志 search_log.json。")