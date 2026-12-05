import re
from typing import Any
from urllib.parse import quote_plus
import httpx


async def search_web(query: str, tavily_key: str = "", max_results: int = 5) -> list[dict[str, str]]:
    """
    Searches the live web for fresh solutions/information.
    Uses Tavily Search API if tavily_key is provided; otherwise falls back to free DuckDuckGo HTML search.
    """
    clean_query = query.strip()
    if not clean_query:
        return []

    if tavily_key.strip():
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": tavily_key.strip(),
                        "query": clean_query,
                        "search_depth": "basic",
                        "max_results": max_results,
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return [
                        {
                            "title": item.get("title", "Source"),
                            "url": item.get("url", ""),
                            "snippet": item.get("content", "")[:500],
                        }
                        for item in data.get("results", [])[:max_results]
                    ]
        except Exception:
            pass

    # Free fallback: DuckDuckGo lite HTML search (no API key required)
    results: list[dict[str, str]] = []
    try:
        url = f"https://html.duckduckgo.com/html/?q={quote_plus(clean_query)}"
        headers = {"User-Agent": "Mozilla/5.0 (compatible; AICouncilBot/1.0)"}
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                html = resp.text
                links = re.findall(
                    r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                    html,
                    flags=re.DOTALL,
                )
                snippets = re.findall(
                    r'<a[^>]*class="result__snippet"[^>]*>(.*?)</a>',
                    html,
                    flags=re.DOTALL,
                )
                for idx, (href, raw_title) in enumerate(links[:max_results]):
                    title = re.sub(r"<[^>]+>", "", raw_title).strip()
                    snippet = re.sub(r"<[^>]+>", "", snippets[idx]).strip() if idx < len(snippets) else ""
                    if href and title:
                        results.append({"title": title, "url": href, "snippet": snippet[:450]})
    except Exception:
        pass

    return results


def format_search_context(results: list[dict[str, str]]) -> str:
    if not results:
        return ""
    lines = ["=== LIVE WEB SEARCH RESULTS (Use these up-to-date sources in your answer) ==="]
    for i, r in enumerate(results, 1):
        lines.append(f"[{i}] {r['title']} ({r['url']})\n{r['snippet']}\n")
    return "\n".join(lines)
