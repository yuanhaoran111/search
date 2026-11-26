import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
import xml.etree.ElementTree as ET

OPENALEX_URL = "https://api.openalex.org/works"
CROSSREF_URL = "https://api.crossref.org/works"
# NCBI E-utilities 免费接口（无需 Key）：esearch 拿 PMID 列表，esummary 拿元数据
PUBMED_ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
PUBMED_ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
# arXiv 官方 Atom API：限流极严（每 3 秒 1 请求），返回 XML 需解析
ARXIV_URL = "https://export.arxiv.org/api/query"
ARXIV_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
# 脱敏：真实邮箱不进公开代码。优先读环境变量 OPENALEX_MAILTO，
# 未设置时用占位符——功能不受影响，只是不享受 API 的 polite pool 优先通道。
MAILTO = os.environ.get("OPENALEX_MAILTO", "your-email@example.com")
LOG_FILE = Path(__file__).parent / "search_log.json"
COVERAGE_WARNING = (
    "【提示】您正在使用中文检索。当前接入的 OpenAlex、Crossref、PubMed 和 arXiv 对中文文献及其引用数据的"
    "覆盖率有限，部分引用次数可能显示为 0。建议结合其他中文数据库使用。"
)


def _has_chinese(text):
    return any("一" <= ch <= "鿿" for ch in text)


def split_keywords(query):
    """把用户输入按逗号（中英文均可）切分成关键词列表，去首尾空白、去空项。

    例："machine learning, deep learning" -> ["machine learning", "deep learning"]
    单个词（不含逗号）时返回只含一个元素的列表，行为与旧版一致。
    """
    return [k.strip() for k in re.split(r"[,，]", query) if k.strip()]


def _safe_print(text):
    # 调用方（如 Streamlit）的 stdout 可能是 GBK，无法编码的字符降级替换而不是崩溃
    try:
        print(text)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        print(text.encode(enc, errors="replace").decode(enc))


def _write_log(entry):
    """把本次检索记录追加到 search_log.json，保证检索过程可审计。"""
    try:
        logs = []
        if LOG_FILE.exists():
            text = LOG_FILE.read_text(encoding="utf-8").strip()
            if text:
                logs = json.loads(text)
        logs.append(entry)
        # 先编码再写盘，编码失败时不会把原日志截断成空文件
        payload = json.dumps(logs, ensure_ascii=False, indent=2).encode("utf-8")
        LOG_FILE.write_bytes(payload)
    except (OSError, ValueError) as e:
        _safe_print(f"[日志] 写入失败: {e}")


def _rebuild_abstract(inverted_index):
    """OpenAlex 摘要以倒排索引存储（词 -> 位置列表），按位置还原成文本。"""
    if not inverted_index:
        return ""
    positions = {}
    for word, indexes in inverted_index.items():
        for i in indexes:
            positions[i] = word
    return " ".join(positions[i] for i in sorted(positions))


def search_openalex(query):
    """按关键词查询 OpenAlex 文献，返回结果列表；失败时返回空列表。

    query 为原始输入，可含中英文逗号分隔的多个关键词，内部按 OR 逻辑检索。
    """
    keywords = split_keywords(query)
    if not keywords:
        return []
    time.sleep(1)  # 遵守 API 请求间隔，避免触发限流

    # 多关键词用 OR 拼接；每个词仍加引号做短语检索，避免被拆成单字匹配
    params = {
        "search": " OR ".join(f'"{k}"' for k in keywords),
        "per-page": 20,
        "mailto": MAILTO,
    }

    try:
        response = requests.get(OPENALEX_URL, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as e:
        _safe_print(f"[OpenAlex] 请求失败: {e}")
        return []

    results = []
    raw_works = data.get("results", [])
    # 本地过滤兜底（OR 语义）：标题或摘要完整包含任意一个关键词即保留，
    # 防止 API 分词漏进无关文献
    norm_keywords = ["".join(k.split()).casefold() for k in keywords]
    for work in raw_works:
        title = work.get("display_name") or "无标题"
        abstract = _rebuild_abstract(work.get("abstract_inverted_index"))
        title_norm = "".join(title.split()).casefold()
        abstract_norm = "".join(abstract.split()).casefold()
        if not any(k in title_norm or k in abstract_norm for k in norm_keywords):
            continue
        authors = [
            a.get("author", {}).get("display_name", "")
            for a in work.get("authorships", [])
        ]
        location = work.get("primary_location") or {}
        doi = work.get("doi")
        if doi and not doi.startswith("http"):
            doi = f"https://doi.org/{doi}"
        results.append({
            "title": title,
            "authors": authors,
            "year": work.get("publication_year"),
            "doi": doi,
            "url": location.get("landing_page_url") or location.get("pdf_url") or doi,
            "pdf_url": location.get("pdf_url"),
            "abstract": abstract,
            "citations": work.get("cited_by_count") or 0,
            "source": "OpenAlex",
        })

    _safe_print(f"[OpenAlex] API 返回 {len(raw_works)} 条，过滤后保留 {len(results)} 条:")
    for p in results:
        _safe_print(f"  ✓ {p['title']}")
    return results


def search_crossref(query):
    """按关键词查询 CrossRef 文献，返回结果列表；失败时返回空列表。

    query 为原始输入，可含中英文逗号分隔的多个关键词，内部按 OR 逻辑检索。
    """
    keywords = split_keywords(query)
    if not keywords:
        return []
    time.sleep(1)

    # 按要求用 OR 拼接多关键词。注意：CrossRef 的 query 参数本身不解析 OR
    # 运算符（只当普通词参与相关性排序），真正的 OR 语义由下方本地过滤保证。
    params = {
        "query": " OR ".join(keywords),
        "rows": 20,
        "mailto": MAILTO,
    }

    try:
        response = requests.get(CROSSREF_URL, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as e:
        _safe_print(f"[CrossRef] 请求失败: {e}")
        return []

    results = []
    raw_items = data.get("message", {}).get("items", [])
    # 本地过滤兜底（OR 语义）：任意一个关键词完整命中标题或摘要即保留
    norm_keywords = ["".join(k.split()).casefold() for k in keywords]
    for item in raw_items:
        title = (item.get("title") or ["无标题"])[0]
        abstract = item.get("abstract") or ""
        title_norm = "".join(title.split()).casefold()
        abstract_norm = "".join(abstract.split()).casefold()
        if not any(k in title_norm or k in abstract_norm for k in norm_keywords):
            continue
        authors = [
            " ".join(x for x in [a.get("given"), a.get("family")] if x) or a.get("name", "")
            for a in item.get("author", [])
        ]
        date_parts = (item.get("issued") or {}).get("date-parts") or [[None]]
        year = date_parts[0][0] if date_parts[0] else None
        doi = item.get("DOI")
        doi_url = f"https://doi.org/{doi}" if doi else None
        results.append({
            "title": title,
            "authors": authors,
            "year": year,
            "doi": doi_url,
            "url": doi_url,
            "pdf_url": None,
            # CrossRef 摘要带 JATS XML 标签，去掉标签只留正文
            "abstract": re.sub(r"<[^>]+>", " ", abstract).strip(),
            "citations": item.get("is-referenced-by-count") or 0,
            "source": "CrossRef",
        })

    _safe_print(f"[CrossRef] API 返回 {len(raw_items)} 条，过滤后保留 {len(results)} 条:")
    for p in results:
        _safe_print(f"  ✓ {p['title']}")
    return results


def search_pubmed(query):
    """按关键词查询 PubMed 文献，返回结果列表；失败时返回空列表。

    走 NCBI E-utilities 免费接口（无需 Key）：先 esearch 取 PMID 列表，
    再 esummary 取标题/作者/年份/DOI。无 Key 时限 3 请求/秒，故每次请求前
    time.sleep(0.5)（>=0.4s）防止被封 IP。
    PubMed 不提供被引次数，citations 统一记 0，合并排序时自然排在后面。
    """
    keywords = split_keywords(query)
    if not keywords:
        return []
    time.sleep(0.5)  # NCBI 限流间隔，>=0.4s

    # 多关键词用 OR 拼接；加引号做短语检索，避免拆字误命中
    params = {
        "db": "pubmed",
        "term": " OR ".join(f'"{k}"' for k in keywords),
        "retmax": 20,
        "retmode": "json",
    }
    try:
        response = requests.get(PUBMED_ESEARCH_URL, params=params, timeout=10)
        response.raise_for_status()
        ids = response.json().get("esearchresult", {}).get("idlist", [])
    except (requests.RequestException, ValueError) as e:
        _safe_print(f"[PubMed] esearch 请求失败: {e}")
        return []
    if not ids:
        _safe_print("[PubMed] API 返回 0 条，过滤后保留 0 条:")
        return []

    time.sleep(0.5)  # 第二次请求同样遵守限流间隔
    params = {"db": "pubmed", "id": ",".join(ids), "retmode": "json"}
    try:
        response = requests.get(PUBMED_ESUMMARY_URL, params=params, timeout=10)
        response.raise_for_status()
        summary = response.json().get("result", {})
    except (requests.RequestException, ValueError) as e:
        _safe_print(f"[PubMed] esummary 请求失败: {e}")
        return []

    results = []
    # 本地过滤兜底（OR 语义）：esummary 不含摘要，故按标题完整命中任意关键词保留
    norm_keywords = ["".join(k.split()).casefold() for k in keywords]
    for pmid in ids:
        item = summary.get(pmid) or {}
        if not item:
            continue
        title = item.get("title") or "无标题"
        title_norm = "".join(title.split()).casefold()
        if not any(k in title_norm for k in norm_keywords):
            continue
        authors = [a.get("name", "") for a in item.get("authors", []) if a.get("name")]
        # pubdate 形如 "2020 Jan 15" / "2020" / "2020 Jan-Feb"，取其中四位年份
        m_year = re.search(r"\b(?:19|20)\d{2}\b", item.get("pubdate") or "")
        year = int(m_year.group(0)) if m_year else None
        # DOI 容错：优先 articleids 里 idtype=doi；缺失时回退 elocationid；
        # 仍没有则置 None（PubMed 部分文章确实无 DOI）
        doi = None
        for aid in item.get("articleids", []):
            if aid.get("idtype") == "doi" and aid.get("value"):
                doi = aid["value"]
                break
        if not doi:
            m_doi = re.search(r"10\.\d{4,9}/\S+", item.get("elocationid") or "")
            doi = m_doi.group(0) if m_doi else None
        doi_url = f"https://doi.org/{doi}" if doi else None
        results.append({
            "title": title,
            "authors": authors,
            "year": year,
            "doi": doi_url,
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            "pdf_url": None,
            "abstract": "",  # esummary 不返回摘要
            "citations": 0,  # PubMed 无被引次数，默认 0 排后
            "source": "PubMed",
        })

    _safe_print(f"[PubMed] API 返回 {len(ids)} 条，过滤后保留 {len(results)} 条:")
    for p in results:
        _safe_print(f"  ✓ {p['title']}")
    return results


def search_arxiv(query):
    """按关键词查询 arXiv 文献，返回结果列表；失败时返回空列表。

    走 arXiv 官方 Atom API（export.arxiv.org/api/query），返回 XML 用 ElementTree 解析。
    arXiv 限流极严：每 3 秒只允许 1 个请求，故请求前 time.sleep(3)。
    arXiv 不提供被引次数，citations 统一记 0，合并排序时排在后面。
    """
    keywords = split_keywords(query)
    if not keywords:
        return []
    time.sleep(3)  # arXiv 严格限流：每 3 秒 1 请求

    # 多关键词用 OR 拼接；all: 字段加引号做短语检索，避免拆字误命中
    params = {
        "search_query": " OR ".join(f'all:"{k}"' for k in keywords),
        "start": 0,
        "max_results": 20,
    }
    try:
        response = requests.get(ARXIV_URL, params=params, timeout=15)
        response.raise_for_status()
        root = ET.fromstring(response.content)
    except (requests.RequestException, ET.ParseError) as e:
        _safe_print(f"[arXiv] 请求失败: {e}")
        return []

    results = []
    entries = root.findall("atom:entry", ARXIV_NS)
    # 本地过滤兜底（OR 语义）：标题或摘要完整包含任意一个关键词即保留
    norm_keywords = ["".join(k.split()).casefold() for k in keywords]
    for entry in entries:
        # arXiv 的 title/summary 常带换行与多余空白，压成单行便于匹配与展示
        title = re.sub(r"\s+", " ", entry.findtext("atom:title", "", ARXIV_NS) or "").strip() or "无标题"
        abstract = re.sub(r"\s+", " ", entry.findtext("atom:summary", "", ARXIV_NS) or "").strip()
        title_norm = "".join(title.split()).casefold()
        abstract_norm = "".join(abstract.split()).casefold()
        if not any(k in title_norm or k in abstract_norm for k in norm_keywords):
            continue
        authors = [
            a.findtext("atom:name", "", ARXIV_NS)
            for a in entry.findall("atom:author", ARXIV_NS)
        ]
        # published 形如 "2020-01-15T12:00:00Z"，取前四位年份
        m_year = re.search(r"\b(?:19|20)\d{2}\b", entry.findtext("atom:published", "", ARXIV_NS) or "")
        year = int(m_year.group(0)) if m_year else None
        abs_url = entry.findtext("atom:id", "", ARXIV_NS) or None
        pdf_url = None
        for link in entry.findall("atom:link", ARXIV_NS):
            if link.get("title") == "pdf":
                pdf_url = link.get("href")
        doi = entry.findtext("arxiv:doi", "", ARXIV_NS) or None
        doi_url = f"https://doi.org/{doi}" if doi else None
        results.append({
            "title": title,
            "authors": authors,
            "year": year,
            "doi": doi_url,
            "url": abs_url,
            "pdf_url": pdf_url,
            "abstract": abstract,
            "citations": 0,  # arXiv 无被引次数，默认 0 排后
            "source": "arXiv",
        })

    _safe_print(f"[arXiv] API 返回 {len(entries)} 条，过滤后保留 {len(results)} 条:")
    for p in results:
        _safe_print(f"  ✓ {p['title']}")
    return results


if __name__ == "__main__":
    # Windows 控制台默认 GBK，遇到外文作者名会编码报错，强制 UTF-8 并对无法显示的字符降级替换
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    query = input("请输入查询关键词（多个词用逗号分隔）: ").strip()
    keywords = split_keywords(query)

    # 任意一个关键词含中文即触发覆盖率警告
    coverage_warning = COVERAGE_WARNING if any(_has_chinese(k) for k in keywords) else None
    if coverage_warning:
        print(f"\n{coverage_warning}\n")

    openalex_results = search_openalex(query)
    crossref_results = search_crossref(query)
    pubmed_results = search_pubmed(query)
    arxiv_results = search_arxiv(query)
    papers = openalex_results + crossref_results + pubmed_results + arxiv_results

    _write_log({
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "query": query,
        "keywords": keywords,
        "openalex_count": len(openalex_results),
        "crossref_count": len(crossref_results),
        "pubmed_count": len(pubmed_results),
        "arxiv_count": len(arxiv_results),
        "coverage_warning": coverage_warning,
    })

    print(f"\n共获取 {len(papers)} 条结果:\n")
    for i, p in enumerate(papers, 1):
        print(f"{i}. {p['title']}")
        print(f"   作者: {', '.join(p['authors']) or '未知'}")
        print(f"   年份: {p['year']}  DOI: {p['doi']}")
        print(f"   被引次数: {p['citations']}  来源: {p['source']}\n")