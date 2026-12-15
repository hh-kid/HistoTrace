"""Grant administrator access to an existing verified account from the server."""

import argparse
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select

from app.authentication import change_account_role
from app.db import SessionLocal
from app.models import Account
from app.registration import EmailRequest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email")
    args = parser.parse_args()
    try:
        email = EmailRequest(email=args.email).email
    except ValidationError:
        parser.error("请输入有效邮箱")

    with SessionLocal.begin() as db:
        account = db.scalar(select(Account).where(Account.email == email).with_for_update())
        if account is None or account.email_verified_at is None:
            parser.error("请先注册该账号并验证邮箱")
        if account.role != "admin":
            change_account_role(db, account, "admin", datetime.now(UTC))
    print("管理员账号已就绪，请重新登录")


if __name__ == "__main__":
    main()
