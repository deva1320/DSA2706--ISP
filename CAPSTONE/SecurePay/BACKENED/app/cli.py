import os
from pathlib import Path

import click
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from flask.cli import with_appcontext

from app.extensions import db
from app.models.user import VALID_ROLES, User
from app.services.user_service import (
    deactivate_user_account,
    promote_user_to_admin,
    provision_google_user,
)

TEAM_MEMBERS = [
    {
        "full_name": "Voluvoju Deva Chary",
        "role": "merchant",
        "email_env": "TEAM_MERCHANT_EMAIL",
        "merchant_name": "SecurePay Merchant Store",
        "merchant_code": "MRC-DEVA-001",
    },
    {
        "full_name": "Kamasani Lokesh Reddy",
        "role": "customer",
        "email_env": "TEAM_CUSTOMER_EMAIL",
    },
    {
        "full_name": "Kathi Rakesh",
        "role": "admin",
        "email_env": "TEAM_ADMIN_EMAIL",
    },
]


def register_cli_commands(app) -> None:
    """Register Google-only administrative CLI commands (no passwords)."""

    @app.cli.command("bootstrap-admin")
    @click.option("--email", required=True, help="Verified Google email for the admin.")
    @click.option("--full-name", default=None, help="Optional display name.")
    @with_appcontext
    def bootstrap_admin_cmd(email: str, full_name: str | None) -> None:
        """One-time protected bootstrap of the initial administrator account."""
        existing_admin = db.session.query(User).filter(User.role == "admin").first()
        if existing_admin is not None:
            raise click.ClickException(
                "An administrator account already exists. Use 'provision-user' for additional accounts."
            )

        try:
            user = provision_google_user(
                email=email,
                role="admin",
                full_name=full_name,
            )
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc

        click.echo(
            f"Bootstrapped initial admin for {user.email} (id={user.id}). "
            "Google identity will link on first verified Google Sign-In."
        )

    @app.cli.command("provision-user")
    @click.option("--email", required=True, help="Verified Google email address.")
    @click.option(
        "--role",
        required=True,
        type=click.Choice(VALID_ROLES, case_sensitive=False),
        help="Server-enforced application role (merchant, customer, admin).",
    )
    @click.option("--full-name", default=None, help="Optional display name.")
    @click.option("--merchant-name", default=None, help="Optional merchant display name.")
    @click.option("--merchant-code", default=None, help="Optional unique merchant code.")
    @with_appcontext
    def provision_user_cmd(
        email: str,
        role: str,
        full_name: str | None,
        merchant_name: str | None,
        merchant_code: str | None,
    ) -> None:
        """Pre-provision a Google-only user account without passwords."""
        try:
            user = provision_google_user(
                email=email,
                role=role,
                full_name=full_name,
                merchant_name=merchant_name,
                merchant_code=merchant_code,
            )
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc

        click.echo(
            f"Provisioned {user.role} account for {user.email} (id={user.id})."
        )

    @app.cli.command("seed-team")
    @with_appcontext
    def seed_team_cmd() -> None:
        """Provision the three team Google emails (from env vars or prompts, no passwords)."""
        for member in TEAM_MEMBERS:
            email = os.environ.get(member["email_env"]) or click.prompt(
                f"Verified Google email for {member['full_name']} ({member['role']})"
            )
            try:
                user = provision_google_user(
                    email=email,
                    role=member["role"],
                    full_name=member["full_name"],
                    merchant_name=member.get("merchant_name"),
                    merchant_code=member.get("merchant_code"),
                )
                click.echo(
                    f"Provisioned {user.role} account: {user.full_name} <{user.email}>"
                )
            except ValueError as exc:
                click.echo(f"Skipped {member['full_name']}: {exc}")

    @app.cli.command("promote-admin")
    @click.option(
        "--email",
        required=True,
        help="Verified email of the existing user to promote to admin.",
    )
    @click.option(
        "--reason",
        default="explicit_cli_promotion",
        show_default=True,
        help="Audit reason recorded in audit_logs.",
    )
    @click.option(
        "--yes",
        is_flag=True,
        help="Confirm promotion without interactive prompt.",
    )
    @with_appcontext
    def promote_admin_cmd(email: str, reason: str, yes: bool) -> None:
        """Safely promote an existing user account to 'admin' while preserving google_sub."""
        normalized_email = email.strip().lower()
        if not yes:
            click.confirm(
                f"Promote existing user '{normalized_email}' to role 'admin'?",
                abort=True,
            )

        try:
            user, previous_role = promote_user_to_admin(
                normalized_email,
                reason=reason,
            )
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc

        click.echo(
            f"Promoted {user.email} (id={user.id}) from '{previous_role}' to '{user.role}' "
            f"(google_sub preserved: {bool(user.google_sub)})."
        )

    @app.cli.command("deactivate-user")
    @click.option("--email", required=True, help="Email of the user to deactivate.")
    @with_appcontext
    def deactivate_user_cmd(email: str) -> None:
        """Deactivate a user account and revoke all active server sessions."""
        try:
            user, revoked = deactivate_user_account(email)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc

        click.echo(
            f"Deactivated {user.email} and revoked {revoked} active session(s)."
        )

    @app.cli.command("generate-qr-keys")
    @click.option(
        "--out-dir",
        default="keys",
        show_default=True,
        help="Directory inside BACKENED/ (gitignored) to write PEM files.",
    )
    @click.option(
        "--force",
        is_flag=True,
        help="Overwrite existing PEM files if present.",
    )
    def generate_qr_keys_cmd(out_dir: str, force: bool) -> None:
        """Generate an ECDSA NIST P-256 keypair for Stage 3 signed QR codes."""
        target_dir = Path(out_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        priv_path = target_dir / "qr_private_key.pem"
        pub_path = target_dir / "qr_public_key.pem"

        if (priv_path.exists() or pub_path.exists()) and not force:
            raise click.ClickException(
                f"Key files already exist in '{target_dir}'. Pass --force to overwrite."
            )

        private_key = ec.generate_private_key(ec.SECP256R1())
        priv_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        pub_pem = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )

        priv_path.write_bytes(priv_pem)
        pub_path.write_bytes(pub_pem)
        click.echo(f"Generated ECDSA P-256 keypair in '{target_dir}'.")
        click.echo(f"Set QR_SIGNING_KEY_PATH={priv_path.as_posix()} in BACKENED/.env")
