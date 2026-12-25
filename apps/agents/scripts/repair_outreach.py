"""One-off repair of the MSAs and mosques saved before the outreach quality rules (issue_radar/outreach_quality.py).

By default it only reports what it would change and changes nothing. With --apply it folds duplicates into one row,
deletes those duplicates and the MSAs too vague to reach (no school, no website of their own, not marked by you), moves
directory, news and social-post links out of the contact, cleans the text, fills cities a name gives and caps fits their
reasons don't back up. Back up data/issue-radar.db before --apply.

Run from the api folder:  .venv/Scripts/python scripts/repair_outreach.py [--apply] [--db sqlite:///data/issue-radar.db] [--examples 5]
"""

import argparse
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlmodel import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from issue_radar.db import make_engine  # noqa: E402
from issue_radar.models import OutreachOrg  # noqa: E402
from issue_radar.outreach_quality import RepairPlan, apply_repair, plan_repair  # noqa: E402


def report(plan: RepairPlan, session: Session, examples: int) -> str:
    lines = [f"{name}: {count}" for name, count in plan.summary().items()]
    names = {org_id: (session.get(OutreachOrg, org_id) or OutreachOrg(name="?", kind="", key="", state="", url="")).name for org_id in plan.vague}
    if examples:
        lines.append("")
        lines.append("Examples of duplicates (kept id <- deleted ids):")
        for kept, dropped in plan.merges[:examples]:
            org = session.get(OutreachOrg, kept)
            lines.append(f"  {kept} {org.name if org else '?'} ({org.school if org else ''}) <- {dropped}")
        lines.append("Examples of rows too vague to reach:")
        lines.extend(f"  {org_id} {names[org_id]}" for org_id in plan.vague[:examples])
        for field in ("contact", "name", "city", "fit"):
            shown = [fix for fix in plan.fixes if field in fix.changes][:examples]
            if shown:
                lines.append(f"Examples of {field} changes:")
                lines.extend(f"  {fix.id} {fix.name}: {fix.changes[field][0]!r} -> {fix.changes[field][1]!r}" for fix in shown)
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="make the changes (default: only report them)")
    parser.add_argument("--db", default="sqlite:///data/issue-radar.db")
    parser.add_argument("--examples", type=int, default=5)
    args = parser.parse_args()
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    url = args.db
    if not args.apply and url.startswith("sqlite:///") and "?" not in url:  # a dry run opens the file read-only
        url = f"sqlite:///file:{url.removeprefix('sqlite:///')}?mode=ro&uri=true"
    engine = make_engine(url) if args.apply else create_engine(url)  # applying may touch tables an old database lacks
    with Session(engine) as session:
        plan = plan_repair(session)
        print(report(plan, session, args.examples))
        if args.apply:
            apply_repair(session, plan)
            print("\nApplied.")
        else:
            print("\nDry run: nothing changed. Run again with --apply to make these changes.")


if __name__ == "__main__":
    main()
