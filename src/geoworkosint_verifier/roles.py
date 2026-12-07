"""Roles (PLAT-01): who may record what in a case, decided from the ledger alone.

Roles are given when a person's key is introduced (``key.create``, optional ``roles``) and changed by
``role.set`` events. The person who opens the case is case lead, investigator and reviewer. A person
introduced without stated roles is an investigator and a reviewer, which is how cases written before roles
existed are read. Every event is checked against the roles its signer held just before it.

    case_lead      manages people, keys, roles and settings; removes objects; may also do everything an
                   investigator does
    investigator   acquires, derives, analyses, writes claims, exports and transfers
    reviewer       reviews other people's claims
    auditor        reads (logged views), notes, incidents, checkpoints and anchors only
    read_only      logged views only

Standard library only, like the rest of the verifier.
"""

from __future__ import annotations

from typing import Any

ROLES = ("case_lead", "investigator", "reviewer", "auditor", "read_only")
CREATOR_ROLES = ("case_lead", "investigator", "reviewer")
DEFAULT_ROLES = ("investigator", "reviewer")

ANYONE = frozenset(ROLES)
WORKERS = frozenset({"case_lead", "investigator"})
LEAD = frozenset({"case_lead"})
# event type -> roles allowed (None: decided by a rule below)
BY_TYPE: dict[str, frozenset[str] | None] = {
    "case.create": None, "key.create": None, "key.revoke": None, "role.set": LEAD, "config.change": LEAD,
    "tombstone": LEAD, "ingest": WORKERS, "derive": None, "object.export": WORKERS, "transfer.out": WORKERS,
    "transfer.in": ANYONE, "transfer.abort": WORKERS, "backup.create": WORKERS, "backup.restore": LEAD,
    "view": ANYONE, "note": frozenset({"case_lead", "investigator", "reviewer", "auditor"}),
    "incident": ANYONE, "checkpoint": ANYONE, "anchor": ANYONE,
}


class RoleBook:
    """Each person's roles as the ledger has set them, event by event."""

    def __init__(self) -> None:
        self.roles: dict[str, frozenset[str]] = {}
        self.restricted: frozenset[str] = frozenset()     # objects restricted to case leads (data protection)

    def of(self, user_id: str) -> frozenset[str]:
        return self.roles.get(user_id, frozenset())

    # ---------------------------------------------------------------- permission
    def denied(self, ev: dict[str, Any], key_user: dict[str, str]) -> str | None:
        """Why the event's signer may not record it (None if they may). ``key_user`` maps key ids to users."""
        etype, params, actor = ev["type"], ev.get("params") or {}, ev["actor"]
        user = actor["user_id"]
        held = self.of(user)
        if etype == "case.create":
            return None
        if etype == "key.create":
            if params.get("user_id") == user and held:
                return None                      # a person adds a new key for themselves (rotation)
            return None if "case_lead" in held else "only a case lead may introduce another person's key"
        if etype == "key.revoke":
            if key_user.get(params.get("key_id")) == user:
                return None                      # a person may always revoke their own key
            return None if "case_lead" in held else "only a case lead may revoke another person's key"
        if etype in ("view", "derive", "object.export") and self.restricted and "case_lead" not in held:
            touched = [i.get("sha256") for i in ev.get("inputs") or [] if i.get("sha256") in self.restricted]
            if touched:
                return f"object {touched[0][:12]}... is restricted to case leads (data protection)"
        if etype in ("backup.create", "transfer.out") and self.restricted and "case_lead" not in held:
            # a backup, replica or custody transfer carries every object, restricted ones included
            return f"{etype} copies the whole case, which holds objects restricted to case leads (data protection)"
        if etype == "config.change" and params.get("key") == "confidence_scale":
            allowed = WORKERS                    # recording the installation's fixed scale is not a choice
            return None if held & allowed else "recording the confidence scale needs an investigator or case lead"
        if etype == "derive":
            action = str(params.get("action") or "")
            if action.startswith("review.") and action != "review.response":
                return None if "reviewer" in held else "only a reviewer may review a claim"
            allowed = WORKERS
        else:
            allowed = BY_TYPE.get(etype, WORKERS)
        if allowed is None or held & allowed:
            return None
        return f"{etype} needs one of the roles {', '.join(sorted(allowed))}; {user} holds {', '.join(sorted(held)) or 'none'}"

    # ---------------------------------------------------------------- changes
    def apply(self, ev: dict[str, Any]) -> str | None:
        """Update the roles after an event; returns a problem with the event's role content, if any."""
        etype, params = ev["type"], ev.get("params") or {}
        if etype == "case.create":
            self.roles[params.get("user_id")] = frozenset(CREATOR_ROLES)
        elif etype == "key.create":
            uid = params.get("user_id")
            stated = params.get("roles")
            if stated is not None:
                if not _valid(stated):
                    return "key.create names unknown roles"
                self.roles[uid] = frozenset(stated)
            elif uid not in self.roles:
                self.roles[uid] = frozenset(DEFAULT_ROLES)
        elif etype == "config.change" and params.get("key") == "dp_restricted":
            value = params.get("new_value")
            if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                return "dp_restricted must be a list of object hashes"
            self.restricted = frozenset(value)
        elif etype == "role.set":
            uid, stated = params.get("user_id"), params.get("roles")
            if uid not in self.roles:
                return "role.set names a person without a key in this case"
            if not _valid(stated):
                return "role.set names unknown roles"
            after = dict(self.roles)
            after[uid] = frozenset(stated)
            if not any("case_lead" in r for r in after.values()):
                return "role.set would leave the case without a case lead"
            self.roles = after
        return None


def _valid(stated: Any) -> bool:
    return isinstance(stated, list) and all(r in ROLES for r in stated) and len(set(stated)) == len(stated)
