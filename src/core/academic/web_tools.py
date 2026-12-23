"""Web tools: webpage fetching, search engines, Wikipedia and GitHub repos."""
import ipaddress
import json
import re
import socket
import urllib.parse
from typing import Literal

from src.core.academic.base import (
    logger, mcp_request, simple_retry, global_rate_limiter,
)

__all__ = [
    "fetch_webpage_content", "search_web",
    "fetch_wikipedia_summary",
]


#: 网页正文交给模型的字符上限：脱离运行时直接调用时的兜底。运行时会把窗口预算
#: 注入 ``max_chars``（见 AgentRuntime._fit_result_budget），届时以注入值为准。
_WEB_CONTENT_CHARS = 30000


@simple_retry(max_attempts=2, delay=1)
def fetch_webpage_content(url: str, timeout: int = 15,
                          max_chars: int = _WEB_CONTENT_CHARS) -> str:
    logger.info(f"Task: Fetch Webpage | URL: '{url}' | max_chars: {max_chars}")
    if not url.startswith(("http://", "https://")): return json.dumps(
        {"status": "error", "message": "Security Error: Only HTTP(S) allowed."})
    parsed_url = urllib.parse.urlparse(url)
    hostname = parsed_url.hostname
    if hostname in ['localhost', 'broadcasthost'] or hostname.endswith('.local'):
        return json.dumps({"status": "error", "message": "Security Error: Local network access forbidden."})
    try:
        ip_obj = ipaddress.ip_address(socket.gethostbyname(hostname))
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local:
            return json.dumps(
                {"status": "error", "message": "Security Error: Probing internal network IPs is forbidden."})
    except Exception:
        pass

    # 若启用了 DeepSeek 原生网页搜索与抓取，优先调用 POST /v1/tools/fetch 获取干净 Markdown，
    # 失败时无缝回退到本地 HTTP + BeautifulSoup 抓取。
    try:
        from src.core.deepseek_tools import deepseek_web_fetch, is_deepseek_web_search_enabled
        if is_deepseek_web_search_enabled():
            ds_fetched = deepseek_web_fetch(url, timeout=max(float(timeout), 20.0))
            if ds_fetched and ds_fetched.get("content"):
                text_content = ds_fetched["content"]
                raw_chars = len(text_content)
                truncated = raw_chars > max_chars
                if truncated:
                    text_content = text_content[:max_chars] + "\n...[Content truncated]"
                return json.dumps(
                    {
                        "status": "success",
                        "source": "deepseek_fetch",
                        "url": url,
                        "title": ds_fetched.get("title") or "",
                        "content": text_content,
                        "truncated": truncated,
                        "chars": raw_chars,
                    },
                    ensure_ascii=False,
                )
    except Exception as ds_exc:
        logger.debug("DeepSeek Fetch API fallback to direct HTTP for '%s': %s", url, ds_exc)

    try:
        res = mcp_request("GET", url, timeout=timeout)
        res.raise_for_status()
        html_content = res.text
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_content, 'html.parser')

        for script_or_style in soup(["script", "style", "noscript", "header", "footer", "nav", "aside"]):
            script_or_style.decompose()

        text_content = soup.get_text(separator=' ', strip=True)
        raw_chars = len(text_content)
        truncated = raw_chars > max_chars
        if truncated:
            text_content = text_content[:max_chars] + "\n...[Content truncated]"
            logger.info(f"Webpage text truncated: {raw_chars} -> {max_chars} chars | URL: '{url}'")

        return json.dumps({"status": "success", "url": url, "content": text_content,
                           "truncated": truncated, "chars": raw_chars}, ensure_ascii=False)

    except Exception as e:
        err_str = str(e)
        if "403" in err_str or "Forbidden" in err_str:
            err_str += " (Access Denied: The website actively blocks automated access or requires a subscription/captcha.)"
        elif "404" in err_str or "Not Found" in err_str:
            err_str += " (Not Found: The page does not exist.)"
        return json.dumps({"status": "error", "message": err_str})


@simple_retry(max_attempts=2, delay=1)
def search_web(query: str, engine: Literal["duckduckgo", "google", "bing", "baidu"] = "duckduckgo",
               max_results: int = 3) -> str:
    logger.info(f"Task: Web Search ({engine}) | Query: '{query}'")
    try:
        # 若启用了 DeepSeek 原生网页搜索，优先调用 POST /v1/tools/search；
        # 失败或返回空列表时回退到传统搜索引擎。
        try:
            from src.core.deepseek_tools import deepseek_web_search, is_deepseek_web_search_enabled
            if is_deepseek_web_search_enabled():
                ds_results = deepseek_web_search(query, count=max(1, min(int(max_results or 5), 50)))
                if ds_results:
                    return json.dumps(
                        {"status": "success", "source": "deepseek_search", "results": ds_results[:max_results]},
                        ensure_ascii=False,
                    )
        except Exception as ds_exc:
            logger.debug("DeepSeek Search API fallback to '%s': %s", engine, ds_exc)

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8,zh;q=0.7"
        }
        results = []
        from bs4 import BeautifulSoup

        safe_query = urllib.parse.quote(query)

        if engine == "duckduckgo":
            # 使用 DuckDuckGo HTML 端点替代 Lite 端点以绕过部分限制
            url = "https://html.duckduckgo.com/html/"
            data = {"q": query}
            headers.update({"Origin": "https://html.duckduckgo.com", "Referer": "https://html.duckduckgo.com/",
                            "Content-Type": "application/x-www-form-urlencoded"})
            res = mcp_request("POST", url, data=data, headers=headers, timeout=10)
            res.raise_for_status()
            soup = BeautifulSoup(res.text, 'html.parser')

            # 更新针对 HTML 端点的 CSS 类名解析逻辑
            for div in soup.find_all('div', class_=re.compile(r'result ')):
                if len(results) >= max_results: break
                a = div.find('a', class_='result__url')
                if not a: continue

                title_elem = div.find('h2', class_='result__title')
                title = title_elem.get_text(strip=True) if title_elem else a.get_text(strip=True)
                link = a.get('href', '')
                snippet_div = div.find('a', class_='result__snippet')
                snippet = snippet_div.get_text(separator=" ", strip=True) if snippet_div else "No abstract."

                if link and not link.startswith(('/', 'duckduckgo.com')):
                    results.append(
                        {"cite_link": link, "title": title, "url": link,
                         "snippet": snippet})

        elif engine == "bing":
            url = f"https://www.bing.com/search?q={safe_query}"
            res = mcp_request("GET", url, headers=headers, timeout=10)
            res.raise_for_status()
            soup = BeautifulSoup(res.text, 'html.parser')
            for li in soup.find_all('li', class_='b_algo'):
                if len(results) >= max_results: break
                h2 = li.find('h2')
                a = h2.find('a') if h2 else None
                if not a or not a.get('href'): continue
                title = a.get_text(strip=True)
                link = a.get('href')
                snippet_div = li.find('div', class_='b_caption') or li.find('p')
                snippet = snippet_div.get_text(separator=" ", strip=True) if snippet_div else "No abstract."
                results.append({"cite_link": link, "title": title, "url": link,
                                "snippet": snippet})


        elif engine == "google":
            url = f"https://www.google.com/search?q={safe_query}"
            res = mcp_request("GET", url, headers=headers, timeout=10)
            res.raise_for_status()
            soup = BeautifulSoup(res.text, 'html.parser')
            for div in soup.find_all('div', class_='g'):
                if len(results) >= max_results: break
                a = div.find('a')
                h3 = div.find('h3')
                if not a or not a.get('href') or not h3: continue
                title = h3.get_text(strip=True)
                link = a.get('href')
                snippet_div = div.find('div', class_='VwiC3b') or div.find('div',
                                                                           style=re.compile(r'-webkit-line-clamp'))
                snippet = snippet_div.get_text(separator=" ", strip=True) if snippet_div else "No abstract."
                results.append({"cite_link": link, "title": title, "url": link,
                                "snippet": snippet})

        elif engine == "baidu":
            url = f"https://www.baidu.com/s?wd={safe_query}"
            res = mcp_request("GET", url, headers=headers, timeout=10)
            res.raise_for_status()
            soup = BeautifulSoup(res.text, 'html.parser')
            for div in soup.find_all('div', class_=re.compile(r'result c-container')):
                if len(results) >= max_results: break
                h3 = div.find('h3')
                a = h3.find('a') if h3 else None
                if not a or not a.get('href'): continue
                title = a.get_text(strip=True)
                link = a.get('href')
                snippet_div = div.find('div', class_=re.compile(r'c-abstract'))
                snippet = snippet_div.get_text(separator=" ", strip=True) if snippet_div else "No abstract."
                results.append({"cite_link": link, "title": title, "url": link,
                                "snippet": snippet})

        if not results:
            return json.dumps({"status": "error",
                               "message": f"{engine.capitalize()} blocked the request or returned no results. Try another engine or 'search_academic_literature'."})

        return json.dumps({
            "status": "success",
            "engine": engine.capitalize(),
            "query": query,
            "results": results
        }, ensure_ascii=False)

    except ImportError:
        logger.error("Missing library: beautifulsoup4")
        return json.dumps({"status": "error", "message": "Please install beautifulsoup4 via pip."})
    except Exception as e:
        logger.error(f"Web search failed: {e}")
        return json.dumps({"status": "error",
                           "message": f"Search engine error: {str(e)}. Consider using 'duckduckgo' if 403 Forbidden occurs."})


@simple_retry(max_attempts=2, delay=1)
def fetch_wikipedia_summary(query: str, language: str = "en") -> str:
    logger.info(f"Task: Wikipedia Extract | Query: '{query}'")
    try:
        url = f"https://{language}.wikipedia.org/w/api.php"
        params = {"action": "query", "prop": "extracts", "exchars": 1500, "explaintext": 1, "generator": "search",
                  "gsrsearch": query, "gsrlimit": 1, "format": "json"}
        res = mcp_request("GET", url, params=params, timeout=10)
        res.raise_for_status()
        pages = res.json().get("query", {}).get("pages", {})
        if not pages: return json.dumps({"status": "error", "message": "No Wikipedia article found."})
        page = list(pages.values())[0]
        return json.dumps({
            "status": "success",
            "results": [{
                "title": page.get("title", ""),
                "abstract": page.get("extract", "").strip(),
                "url": f"https://{language}.wikipedia.org/wiki/{urllib.parse.quote(page.get('title', ''))}"
            }]
        }, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)})
