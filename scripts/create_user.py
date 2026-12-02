"""Create a user and print a new API token (shown once; only its hash is stored).

    python -m scripts.create_user alice@example.org
    python -m scripts.create_user alice@example.org --rotate   # issue a new token
"""

import argparse
import asyncio

from sqlalchemy import select

from app.auth import hash_token, new_token
from app.db.models import User
from app.db.session import worker_session


async def main(email: str, rotate: bool) -> None:
    token = new_token()
    async with worker_session() as session:
        user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user and not rotate:
            raise SystemExit(f"user {email} exists; use --rotate to issue a new token")
        if user:
            user.api_token_hash = hash_token(token)
        else:
            session.add(User(email=email, api_token_hash=hash_token(token)))
        await session.commit()
    print(f"user: {email}\ntoken: {token}\n(store it now; it cannot be shown again)")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("email")
    p.add_argument("--rotate", action="store_true")
    a = p.parse_args()
    asyncio.run(main(a.email, a.rotate))
