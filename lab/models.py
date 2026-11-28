#!/usr/bin/env python3
"""List OpenRouter models you can use for free today, open-weight ones first.

  python lab/models.py          # free open-weight models (have a Hugging Face id)
  python lab/models.py --all    # every :free model

Free models are limited per account (about 20 requests/minute and 50/day before any credit purchase),
so use them for the smoke eval and manual testing, not for the traffic bot.
"""
import argparse

import httpx


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="include free models without open weights")
    a = ap.parse_args()
    data = httpx.get("https://openrouter.ai/api/v1/models", timeout=20).json()["data"]
    free = [m for m in data if m["id"].endswith(":free")]
    rows = [m for m in free if a.all or m.get("hugging_face_id")]
    rows.sort(key=lambda m: (not m.get("hugging_face_id"), m["id"]))
    print(f"{len(rows)} free models{'' if a.all else ' with open weights'}:\n")
    for m in rows:
        print(f"  {m['id']:60s} ctx {m.get('context_length', '?'):>7}  {m.get('hugging_face_id') or '(closed weights)'}")
    print("\nUse one with:  LLM_PROVIDER=openrouter  LLM_MODEL=<id>  OPENROUTER_API_KEY=<your key>  in .env")


if __name__ == "__main__":
    main()
