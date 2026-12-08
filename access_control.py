def normalize_email(email):
    return email.strip().casefold() if isinstance(email, str) else ""


def roles_for_user(email, admin_emails, student_email_domains, has_contact_link):
    normalized_email = normalize_email(email)
    if normalized_email.count("@") != 1:
        return set()
    local_part, email_domain = normalized_email.split("@", 1)
    if (
        not local_part
        or not email_domain
        or any(character.isspace() for character in normalized_email)
    ):
        return set()

    roles = set()
    if normalized_email in {
        normalize_email(allowed_email) for allowed_email in admin_emails
    }:
        roles.add("security_admin")

    allowed_domains = {
        domain.strip().casefold().lstrip("@")
        for domain in student_email_domains
        if isinstance(domain, str) and domain.strip()
    }
    if email_domain in allowed_domains:
        roles.add("student")
    if has_contact_link:
        roles.add("trusted_contact")
    return roles
