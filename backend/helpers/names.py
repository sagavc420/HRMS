"""Employee display name — first + middle + last, everywhere."""


def full_name(emp: dict) -> str:
    if not emp:
        return ""
    parts = [emp.get("first_name"), emp.get("middle_name"), emp.get("last_name")]
    name = " ".join(str(p).strip() for p in parts if p and str(p).strip())
    return name or (emp.get("name") or "").strip()


NAME_FIELDS = {"first_name": 1, "middle_name": 1, "last_name": 1}
