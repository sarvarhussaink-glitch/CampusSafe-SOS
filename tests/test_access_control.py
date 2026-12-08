import unittest

from access_control import normalize_email, roles_for_user


class AccessControlTests(unittest.TestCase):
    def test_normalizes_email_case_and_whitespace(self):
        self.assertEqual(normalize_email(" Student@School.edu "), "student@school.edu")

    def test_assigns_admin_by_exact_email(self):
        self.assertEqual(
            roles_for_user(
                "ADMIN@school.edu",
                ["admin@school.edu"],
                [],
                False,
            ),
            {"security_admin"},
        )

    def test_assigns_student_only_for_configured_domain(self):
        self.assertEqual(
            roles_for_user("learner@school.edu", [], ["school.edu"], False),
            {"student"},
        )
        self.assertEqual(
            roles_for_user("learner@sub.school.edu", [], ["school.edu"], False),
            set(),
        )

    def test_allows_multiple_roles(self):
        self.assertEqual(
            roles_for_user(
                "person@school.edu",
                ["person@school.edu"],
                ["school.edu"],
                True,
            ),
            {"security_admin", "student", "trusted_contact"},
        )

    def test_rejects_missing_or_malformed_email(self):
        self.assertEqual(roles_for_user("", ["admin@school.edu"], [], True), set())
        self.assertEqual(roles_for_user("not-an-email", [], ["school.edu"], False), set())
        self.assertEqual(
            roles_for_user("student@school@school.edu", [], ["school.edu"], False),
            set(),
        )


if __name__ == "__main__":
    unittest.main()
