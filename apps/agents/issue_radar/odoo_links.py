"""What Odoo knows about a find (its fixed identity, its pending markers and the lead it became) follows the find when a
repair or merge deletes it, so a new find that later takes the deleted one's number never inherits any of it."""

from typing import Optional

from sqlmodel import Session, select

from .models import OdooAlias, OdooExport, OdooLink


def marker(kind: str, item_id: int, print_: str) -> str:
    """The find's own ID, written as a paragraph after everything quoted from a source, so a send can tell which finds
    Odoo already has."""
    return f"Wasat agents ID: {kind}-{item_id}-{print_}."


def retire(session: Session, kind: str, dropped_id: int, kept_id: Optional[int] = None) -> None:
    """Called before a find is deleted. Merged into kept_id: a lead it was sent as moves to the kept find (unless that
    one was sent too), and a send whose answer was lost stays findable by the kept find through the dropped find's
    marker. Deleted outright: all of it goes."""
    link = session.exec(select(OdooLink).where(OdooLink.kind == kind, OdooLink.item_id == dropped_id)).first()
    kept_link = kept_id is not None and session.exec(select(OdooLink).where(OdooLink.kind == kind, OdooLink.item_id == kept_id)).first()
    pending = [] if link is not None else [
        marker(kind, dropped_id, export.fingerprint)
        for export in session.exec(select(OdooExport).where(OdooExport.kind == kind, OdooExport.item_id == dropped_id)).all()
    ]
    aliases = session.exec(select(OdooAlias).where(OdooAlias.kind == kind, OdooAlias.item_id == dropped_id)).all()
    for export in session.exec(select(OdooExport).where(OdooExport.kind == kind, OdooExport.item_id == dropped_id)).all():
        session.delete(export)
    if kept_id is None or kept_link:  # nothing to carry over: the kept find already has its lead
        for alias in aliases:
            session.delete(alias)
        if link is not None:
            session.delete(link)
        return
    for alias in aliases:
        alias.item_id = kept_id
        session.add(alias)
    for text in pending:
        session.add(OdooAlias(kind=kind, item_id=kept_id, marker=text))
    if link is not None:
        link.item_id = kept_id
        session.add(link)
