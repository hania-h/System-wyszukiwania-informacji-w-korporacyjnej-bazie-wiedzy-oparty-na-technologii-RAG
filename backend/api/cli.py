import argparse
import asyncio
import getpass
import secrets
import sys

from sqlalchemy import func, select

from api import security as auth
from api.security import ServiceError
from shared.db import AsyncSessionLocal, Collection, Document, Grant, User, init_db


def _password(args) -> tuple[str, bool]:
    if args.generate:
        return secrets.token_urlsafe(10), True
    if args.password:
        return args.password, False
    first = getpass.getpass("Hasło: ")
    if first != getpass.getpass("Powtórz hasło: "):
        raise ServiceError(400, "Hasła się różnią")
    return first, False


async def run(args, db) -> None:
    c = args.cmd
    if c == "init-db":
        await init_db()
        print("Tabele utworzone / aktualne.")
    elif c == "create-user":
        password, generated = _password(args)
        user = await auth.create_user(db, args.email, args.name or args.email, password, args.admin)
        auth.audit(db, None, "user.create", user.email, detail={"is_admin": user.is_admin})
        print(f"Utworzono {user.email}{' (admin)' if user.is_admin else ''}")
        if generated:
            print(f"Hasło tymczasowe: {password}")
    elif c == "set-password":
        user = await auth.find_user(db, args.email)
        password, generated = _password(args)
        await auth.set_password(db, user, password)
        auth.audit(db, None, "user.update", user.email, detail={"password": "reset"})
        print(f"Zmieniono hasło {user.email} (stare sesje unieważnione)")
        if generated:
            print(f"Hasło tymczasowe: {password}")
    elif c == "set-user":
        user = await auth.find_user(db, args.email)
        await auth.update_user(db, user, is_admin=True if args.admin else False if args.no_admin else None,
                               is_active=True if args.enable else False if args.disable else None)
        auth.audit(db, None, "user.update", user.email, detail={"is_admin": user.is_admin, "is_active": user.is_active})
        print(f"{user.email}: admin={user.is_admin}, aktywny={user.is_active}")
    elif c == "delete-user":
        await auth.delete_user(db, await auth.find_user(db, args.email))
        auth.audit(db, None, "user.delete", args.email)
        print(f"Usunięto {args.email}")
    elif c == "list-users":
        for u in (await db.execute(select(User).order_by(User.email))).scalars():
            print(f"{u.email:40} {u.full_name:30} {'admin' if u.is_admin else '':6} "
                  f"{'' if u.is_active else 'NIEAKTYWNY'}")
    elif c == "create-collection":
        col = await auth.create_collection(db, args.name)
        auth.audit(db, None, "collection.create", col.name, col.id)
        print(f"Utworzono kolekcję {col.name} ({col.id})")
    elif c == "list-collections":
        for col in (await db.execute(select(Collection).order_by(Collection.name))).scalars():
            docs = await db.scalar(select(func.count()).select_from(Document).where(Document.collection_id == col.id))
            who = (await db.execute(select(User.email, Grant.level).join(Grant, Grant.user_id == User.id)
                                    .where(Grant.collection_id == col.id).order_by(User.email))).all()
            print(f"{col.name:30} dokumenty: {docs:<4} dostęp: {', '.join(f'{e}:{l}' for e, l in who) or '-'}")
    elif c == "delete-collection":
        col = await auth.find_collection(db, args.name)
        docs = await db.scalar(select(func.count()).select_from(Document).where(Document.collection_id == col.id))
        if not args.yes and input(f"Usunąć kolekcję {col.name} razem z {docs} dokumentami? Wpisz tak: ").strip().lower() != "tak":
            print("Anulowano")
            return
        auth.audit(db, None, "collection.delete", col.name, col.id, {"documents": docs})
        await db.delete(col)          # kaskadowo: dokumenty, obrazy, chunki, granty
        print(f"Usunięto kolekcję {col.name} (dokumenty: {docs})")
    elif c == "grant":
        col, user = await auth.find_collection(db, args.collection), await auth.find_user(db, args.email)
        await auth.set_grant(db, col, user, args.level)
        auth.audit(db, None, "grant.set", f"{user.email}: {args.level}", col.id)
        print(f"{user.email}: {args.level} w {col.name}")
    elif c == "revoke":
        col, user = await auth.find_collection(db, args.collection), await auth.find_user(db, args.email)
        if await auth.revoke_grant(db, col, user):
            auth.audit(db, None, "grant.revoke", user.email, col.id)
            print("Odebrano dostęp")
        else:
            print("Nie było takiego dostępu")
    await db.commit()


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)

    def password_opts(sp):
        sp.add_argument("--password")
        sp.add_argument("--generate", action="store_true", help="wygeneruj hasło tymczasowe")

    sub.add_parser("init-db")
    sp = sub.add_parser("create-user")
    sp.add_argument("email")
    sp.add_argument("--name")
    sp.add_argument("--admin", action="store_true")
    password_opts(sp)
    sp = sub.add_parser("set-password")
    sp.add_argument("email")
    password_opts(sp)
    sp = sub.add_parser("set-user")
    sp.add_argument("email")
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--admin", action="store_true")
    g.add_argument("--no-admin", action="store_true")
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--enable", action="store_true")
    g.add_argument("--disable", action="store_true")
    sub.add_parser("delete-user").add_argument("email")
    sub.add_parser("list-users")
    sub.add_parser("create-collection").add_argument("name")
    sp = sub.add_parser("delete-collection")
    sp.add_argument("name", help="nazwa lub id")
    sp.add_argument("--yes", action="store_true", help="bez pytania o potwierdzenie")
    sub.add_parser("list-collections")
    for name in ("grant", "revoke"):
        sp = sub.add_parser(name)
        sp.add_argument("collection", help="nazwa lub id")
        sp.add_argument("email")
        if name == "grant":
            sp.add_argument("--level", choices=["read", "review"], default="read")
    return p


async def main(args) -> int:
    async with AsyncSessionLocal() as db:
        try:
            await run(args, db)
            return 0
        except ServiceError as e:
            await db.rollback()
            print(f"Błąd: {e.message}", file=sys.stderr)
            return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(parser().parse_args())))
