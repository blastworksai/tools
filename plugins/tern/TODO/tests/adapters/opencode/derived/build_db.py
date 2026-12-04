"""Builds derived/opencode.db from ../session-records.jsonl: only the session tables the adapter
may ever read, with the real column names and none of the account, credential or kv tables.
Run: python3 build_db.py   (rewrites opencode.db next to this file)."""
import json
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / 'opencode.db'
DB.unlink(missing_ok=True)
con = sqlite3.connect(DB)
con.executescript("""
CREATE TABLE session_v2 (id text PRIMARY KEY, project_id text NOT NULL, directory text NOT NULL,
  title text, version text NOT NULL, agent text, time_created integer NOT NULL, time_updated integer NOT NULL);
CREATE TABLE session_message (id text PRIMARY KEY, session_id text NOT NULL, type text NOT NULL,
  seq integer NOT NULL, time_created integer NOT NULL, time_updated integer NOT NULL, data text NOT NULL);
CREATE TABLE session_part (message_id text NOT NULL, session_id text NOT NULL, ordinal integer NOT NULL,
  type text NOT NULL, call_id text, time_created integer NOT NULL, time_updated integer NOT NULL,
  data text NOT NULL, PRIMARY KEY (message_id, ordinal));
""")
con.execute("INSERT INTO session_v2 VALUES ('ses_probe_alpha_0001','prj_probe','/home/probeuser/work',"
            "'probe session','2.4.4','build',1796386129316,1796386253961)")
for line in HERE.parent.joinpath('session-records.jsonl').read_text().splitlines():
    row = json.loads(line)
    values = row['row']
    con.execute(f"INSERT INTO {row['table']} ({','.join(values)}) VALUES ({','.join('?' * len(values))})",
                list(values.values()))
con.commit()
con.close()
