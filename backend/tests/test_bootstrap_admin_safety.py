import ast
from pathlib import Path
import unittest

from pydantic import EmailStr, TypeAdapter
from sqlalchemy.engine import URL

from bootstrap_admin import (
    BootstrapAbort,
    DatabaseIdentity,
    DevelopmentDatabaseFingerprint,
    assert_configured_target,
    assert_connection_identity,
    load_approved_development_fingerprint,
    normalize_email,
)


def fingerprint(**overrides):
    values = {
        "environment": "development",
        "configured_host": "db.dev.internal",
        "configured_port": 5432,
        "database_name": "flower_dev",
        "server_address": "127.0.0.1",
        "server_port": 5432,
        "session_principal": "flower_bootstrap",
        "effective_principal": "flower_bootstrap",
    }
    values.update(overrides)
    return DevelopmentDatabaseFingerprint(**values)


class BootstrapAdminSafetyTests(unittest.TestCase):
    def test_missing_trusted_fingerprint_fails_closed(self):
        with self.assertRaisesRegex(BootstrapAbort, "no owner-approved"):
            load_approved_development_fingerprint()

    def test_configured_postgres_target_must_match_fingerprint(self):
        target = URL.create(
            "postgresql+psycopg",
            host="db.dev.internal",
            port=5432,
            database="flower_dev",
        )
        assert_configured_target(target, fingerprint())

        for changes in (
            {"environment": "production"},
            {"configured_host": "other.internal"},
            {"configured_port": 5433},
            {"database_name": "other_db"},
        ):
            with self.subTest(changes=changes), self.assertRaises(BootstrapAbort):
                assert_configured_target(target, fingerprint(**changes))

    def test_non_postgres_target_is_rejected(self):
        with self.assertRaisesRegex(BootstrapAbort, "not PostgreSQL"):
            assert_configured_target(
                URL.create("sqlite", database="unused.db"), fingerprint()
            )

    def test_write_identity_requires_server_and_both_principals(self):
        expected = fingerprint()
        actual = DatabaseIdentity(
            database_name="flower_dev",
            server_address="127.0.0.1",
            server_port=5432,
            session_principal="flower_bootstrap",
            effective_principal="flower_bootstrap",
        )
        assert_connection_identity(actual, expected)

        mismatches = (
            {"database_name": "other_db"},
            {"server_address": "127.0.0.2"},
            {"server_port": 5433},
            {"session_principal": "other_login"},
            {"effective_principal": "other_role"},
            {"server_address": None},
        )
        for changes in mismatches:
            values = {
                "database_name": actual.database_name,
                "server_address": actual.server_address,
                "server_port": actual.server_port,
                "session_principal": actual.session_principal,
                "effective_principal": actual.effective_principal,
            }
            values.update(changes)
            with self.subTest(changes=changes), self.assertRaises(BootstrapAbort):
                assert_connection_identity(DatabaseIdentity(**values), expected)

    def test_email_normalization_matches_registration_emailstr(self):
        adapter = TypeAdapter(EmailStr)
        for value in ("Person@Example.COM", " person@example.com "):
            with self.subTest(value=value):
                self.assertEqual(normalize_email(value), str(adapter.validate_python(value)))

    def test_write_transaction_checks_identity_after_lock_before_insert(self):
        source = Path(__file__).parents[1].joinpath("bootstrap_admin.py").read_text(
            encoding="utf-8"
        )
        tree = ast.parse(source)
        main = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "main"
        )
        transaction = next(
            node
            for node in ast.walk(main)
            if isinstance(node, ast.With)
            and any(
                isinstance(item.context_expr, ast.Call)
                and isinstance(item.context_expr.func, ast.Attribute)
                and item.context_expr.func.attr == "begin"
                for item in node.items
            )
        )

        def statement_index(predicate):
            return next(
                index
                for index, statement in enumerate(transaction.body)
                if predicate(statement)
            )

        lock_index = statement_index(
            lambda statement: any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "execute"
                and any(
                    isinstance(argument, ast.Constant)
                    and isinstance(argument.value, str)
                    and "pg_advisory_xact_lock" in argument.value
                    for argument in ast.walk(node)
                )
                for node in ast.walk(statement)
            )
        )
        connection_index = statement_index(
            lambda statement: isinstance(statement, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "write_connection"
                for target in statement.targets
            )
        )
        identity_index = statement_index(
            lambda statement: any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "assert_connection_identity"
                and any(
                    isinstance(child, ast.Name) and child.id == "write_connection"
                    for child in ast.walk(node)
                )
                for node in ast.walk(statement)
            )
        )
        insert_index = statement_index(
            lambda statement: any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add"
                for node in ast.walk(statement)
            )
        )
        self.assertLess(lock_index, connection_index)
        self.assertLess(connection_index, identity_index)
        self.assertLess(identity_index, insert_index)


if __name__ == "__main__":
    unittest.main()
