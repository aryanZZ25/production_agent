"""Run a budgeted, synthetic Gemini smoke test without touching the journal database."""
from pathlib import Path
from tempfile import TemporaryDirectory

from database import init_db
from llm import run_chat_turn


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        db = Path(directory) / "smoke.db"
        init_db(db)
        turn, _, _ = run_chat_turn([{"role": "user", "content": "Today I finished a unit test."}], db_path=db)
        print(turn.assistant_reply)
