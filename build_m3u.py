import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

BASE_STORAGE = os.environ.get("STORAGE_BASE", "https://storage.diziyou.love/episodes").rstrip("/")
QUALITY = os.environ.get("QUALITY", "720p.m3u8").strip("/")
REFERER = os.environ.get("SITE_REFERER", "https://www.diziyou.love/").strip()
GROUP_TITLE = os.environ.get("GROUP_TITLE", "Diziyou").strip()
OUTPUT_FILE = os.environ.get("OUTPUT_FILE", "diziyou.m3u").strip()
KEEP_ORDER = os.environ.get("KEEP_EXISTING_ORDER", "1").strip() == "1"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": REFERER,
    "Origin": REFERER.rstrip("/"),
}

EPISODE_URL_RE = re.compile(r"/episodes/(\d+)/([^/?#]+\.m3u8)", re.IGNORECASE)
EPISODE_ID_RE = re.compile(r"(?:storage\.[^/]+/episodes/|/episodes/)(\d+)", re.IGNORECASE)


def extract_ep_id(url: str) -> str | None:
    m = EPISODE_URL_RE.search(url)
    return m.group(1) if m else None


def parse_existing_m3u(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []

    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        raw_lines = [line.strip() for line in f if line.strip()]

    entries = []
    pending_extinf = None
    pending_opts = []

    for line in raw_lines:
        if line == "#EXTM3U":
            continue
        if line.startswith("#EXTINF:"):
            pending_extinf = line
            pending_opts = []
        elif line.startswith("#"):
            pending_opts.append(line)
        else:
            ep_id = extract_ep_id(line)
            entries.append({
                "ep_id": ep_id,
                "url": line,
                "extinf": pending_extinf or f'#EXTINF:-1 group-title="{GROUP_TITLE}",Bolum {ep_id or "Bilinmeyen"}',
                "opts": pending_opts if pending_opts else [f"#EXTVLCOPT:http-referrer={REFERER}"],
            })
            pending_extinf = None
            pending_opts = []

    return entries


def collect_ids() -> list[str]:
    ids = set()

    scan_sources = []
    for env_key in ("SCAN_URLS", "SCAN_URL"):
        raw = os.environ.get(env_key, "")
        for part in re.split(r"[\s,]+", raw):
            part = part.strip()
            if part.startswith(("http://", "https://")):
                scan_sources.append(part)

    for url in scan_sources:
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            r.raise_for_status()
            for m in EPISODE_ID_RE.findall(r.text):
                ids.add(m)
        except Exception as exc:
            print(f"Kaynak taranamadı ({url}): {exc}")

    for m in re.findall(r"\d+", os.environ.get("EPISODE_IDS", "")):
        ids.add(m)

    start_id = os.environ.get("START_ID", "").strip()
    end_id = os.environ.get("END_ID", "").strip()
    if start_id.isdigit() and end_id.isdigit():
        s, e = int(start_id), int(end_id)
        if s <= e and (e - s) <= 2000:
            for i in range(s, e + 1):
                ids.add(str(i))

    return sorted(ids, key=lambda x: int(x))


def check_episode(ep_id: str) -> dict | None:
    url = f"{BASE_STORAGE}/{ep_id}/{QUALITY}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=12)
        if r.status_code == 200 and ("#EXTM3U" in r.text or "#EXT-X-" in r.text):
            return {
                "ep_id": ep_id,
                "url": url,
                "extinf": f'#EXTINF:-1 group-title="{GROUP_TITLE}",Bolum {ep_id} ({QUALITY})',
                "opts": [f"#EXTVLCOPT:http-referrer={REFERER}"],
            }
    except Exception:
        return None
    return None


def main():
    existing = parse_existing_m3u(OUTPUT_FILE)
    seen_urls = {e["url"] for e in existing}
    seen_ids = {e["ep_id"] for e in existing if e["ep_id"]}

    candidate_ids = [ep_id for ep_id in collect_ids() if ep_id not in seen_ids]
    if not candidate_ids:
        print(f"Yeni aday ID bulunamadı. Mevcut kayıt: {len(existing)}")
        return

    new_entries = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(check_episode, ep_id): ep_id for ep_id in candidate_ids}
        for fut in as_completed(futures):
            entry = fut.result()
            if entry and entry["url"] not in seen_urls and entry["ep_id"] not in seen_ids:
                seen_urls.add(entry["url"])
                seen_ids.add(entry["ep_id"])
                new_entries.append(entry)

    if not new_entries:
        print(f"Yeni aktif yayın bulunamadı. Mevcut {OUTPUT_FILE} korundu ({len(existing)} kayıt).")
        return

    new_entries.sort(key=lambda x: int(x["ep_id"]))
    merged = (
        existing + new_entries
        if KEEP_ORDER
        else sorted(
            existing + new_entries,
            key=lambda x: int(x["ep_id"]) if (x["ep_id"] and x["ep_id"].isdigit()) else 10**12,
        )
    )

    lines = ["#EXTM3U"]
    for item in merged:
        lines.append(item["extinf"])
        lines.extend(item["opts"])
        lines.append(item["url"])

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(f"Eski: {len(existing)} | Yeni: {len(new_entries)} | Toplam: {len(merged)}")


if __name__ == "__main__":
    main()
