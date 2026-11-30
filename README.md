README
======
Quick start
-----------
```
cd /media/extra/OnRamp/assignment/code
cp .env.example .env            # then edit the password
docker compose up -d            # start Postgres in the background
python3 -m venv .venv && source .venv/bin/activate   # private Python env for this project
pip install -r requirements.txt
python fetch_one.py
```
