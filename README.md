# Domus Shopping

A household shopping app for **Domus** — turn purchase receipts into smart restock lists.

## Features

- **Login** — default `Domus` / `1208` (override with env vars)
- **Receipt capture** — live camera + photo upload
- **Receipt reading** — SpaceXAI / xAI vision (`XAI_API_KEY`) with manual edit / type-in fallback
- **Generate List** — recommends items from purchase frequency and typical quantities
- **Checklist** — mark items purchased while shopping
- **Carryover** — unchecked items auto-add to the next generated list; quantities stack if the algorithm also wants more of the same item
- **Recipes** — save ingredients and optionally fold them into a generated list

## Live beta (Fly.io)

| | |
|--|--|
| **URL** | https://domus-shopping.fly.dev |
| **Login** | `Domus` / `1208` |
| **Data** | Persistent volume `/data` (lists, receipts, recipes) |

Redeploy from this Mac:

```bash
cd ~/shopping-ap
fly deploy
```

## Quick start (local)

```bash
cd ~/shopping-ap
cp .env.example .env
# optional: put your XAI_API_KEY in .env for photo OCR

./run.sh
# open http://127.0.0.1:8502
```

Or:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py --server.port 8502
```

## Login

| | |
|--|--|
| Username | `Domus` |
| Password | `1208` |

## How the list algorithm works

1. Each receipt line becomes purchase history (name, qty, date).
2. For each item the app estimates **days between purchases** and **average qty per trip**.
3. When you’re far enough into that cycle (default ~85% of the interval), the item is suggested.
4. On **Generate List**, suggestions are merged with **unchecked items from the previous list**.
5. Same product on both sides → **quantities are added**.

## Data

Local SQLite + uploaded images under `data/` (gitignored).

## Stack

- Python 3.9+
- Streamlit
- SQLite
- SpaceXAI (`https://api.x.ai/v1`) for receipt images
