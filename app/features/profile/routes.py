from flask import flash, jsonify, make_response, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from app.features.auth.forms import TwoFactorCodeForm
from app.features.auth.services import AuthenticationService, TwoFactorService
from app.features.profile import profile_bp
from app.features.profile.forms import UserProfileForm
from app.features.profile.services import UserProfileService

auth_service = AuthenticationService()
user_profile_service = UserProfileService()
two_factor_service = TwoFactorService()

# Secret shown in the QR code while the user has not yet confirmed it with a
# first valid code. It only reaches the database once confirmed.
TWO_FACTOR_SETUP_SESSION_KEY = "two_factor_setup_secret"


@profile_bp.route("/profile/edit", methods=["GET", "POST"])
@login_required
def edit_profile():
    from app.features.auth.repositories import ExternalIdentityRepository

    profile = auth_service.get_authenticated_user_profile()
    if not profile:
        return redirect(url_for("public.index"))

    form = UserProfileForm(obj=profile)
    external_repo = ExternalIdentityRepository()
    identities = external_repo.get_all_by_user(current_user.id)

    if form.validate_on_submit():
        result, errors = user_profile_service.update_profile(profile.id, form)
        if result:
            flash("Profile updated successfully", "success")
            return redirect(url_for("profile.edit_profile"))
        for error_field, error_messages in errors.items():
            for error_message in error_messages:
                flash(f"{error_field}: {error_message}", "error")
        return render_template(
            "profile/edit.html", form=form, identities=identities, two_factor_form=TwoFactorCodeForm()
        )

    return render_template(
        "profile/edit.html",
        form=form,
        profile=profile,
        identities=identities,
        two_factor_form=TwoFactorCodeForm(),
    )


@profile_bp.route("/profile/summary")
@login_required
def my_profile():
    page = request.args.get("page", 1, type=int)
    pagination = user_profile_service.paginate_user_datasets(current_user.id, page=page)

    return render_template(
        "profile/summary.html",
        user_profile=current_user.profile,
        user=current_user,
        datasets=pagination.items,
        pagination=pagination,
        total_datasets=pagination.total,
    )


@profile_bp.route("/api/me", methods=["GET"])
@login_required
def get_my_profile():
    profile = current_user.profile
    if not profile:
        return jsonify({"error": "Profile not found"}), 404

    return jsonify(
        {
            "name": profile.name,
            "surname": profile.surname,
            "affiliation": profile.affiliation,
            "orcid": profile.get_orcid(),
        }
    )


@profile_bp.route("/account/connect/github")
@login_required
def connect_github():
    from flask import session as flask_session

    flask_session["github_connect_mode"] = True
    return redirect(url_for("github.login"))


@profile_bp.route("/account/connect/orcid")
@login_required
def connect_orcid():
    session["orcid_connect_mode"] = True
    return redirect(url_for("orcid.login"))


@profile_bp.route("/account/connect/orcid-with-email", methods=["POST"])
@login_required
def connect_orcid_with_email():
    email = request.form.get("email", "").strip().lower()
    if not email:
        flash("Email is required.", "danger")
        return redirect(url_for("profile.edit_profile"))

    session["orcid_connect_mode"] = True
    session["orcid_connect_email"] = email
    return redirect(url_for("orcid.login"))


@profile_bp.route("/profile/2fa/setup", methods=["GET", "POST"])
@login_required
def two_factor_setup():
    if current_user.has_two_factor_enabled:
        flash("Two-factor authentication is already enabled.", "info")
        return redirect(url_for("profile.edit_profile"))

    pending = session.get(TWO_FACTOR_SETUP_SESSION_KEY)
    if not isinstance(pending, dict) or pending.get("user_id") != current_user.id:
        pending = {"user_id": current_user.id, "secret": two_factor_service.generate_secret()}
        session[TWO_FACTOR_SETUP_SESSION_KEY] = pending
    secret = pending["secret"]

    form = TwoFactorCodeForm()
    error = None
    status = 200
    if request.method == "POST" and form.validate_on_submit():
        recovery_codes = two_factor_service.enable_with_recovery_codes(current_user, secret, form.code.data)
        if recovery_codes is not None:
            session.pop(TWO_FACTOR_SETUP_SESSION_KEY, None)
            flash("Two-factor authentication enabled.", "success")
            return _show_recovery_codes(recovery_codes)
        error = "Invalid code. Check your authenticator app and try again."
        status = 400

    provisioning_uri = two_factor_service.get_provisioning_uri(secret, current_user.email or f"user-{current_user.id}")
    return (
        render_template(
            "profile/two_factor_setup.html",
            form=form,
            secret=secret,
            qr_code=two_factor_service.build_qr_code_data_uri(provisioning_uri),
            error=error,
        ),
        status,
    )


@profile_bp.route("/profile/2fa/disable", methods=["POST"])
@login_required
def two_factor_disable():
    if not current_user.has_two_factor_enabled:
        flash("Two-factor authentication is not enabled.", "info")
        return redirect(url_for("profile.edit_profile"))

    form = TwoFactorCodeForm()
    if form.validate_on_submit() and two_factor_service.disable(current_user, form.code.data):
        flash("Two-factor authentication disabled.", "success")
    else:
        flash("Invalid code. Two-factor authentication is still enabled.", "danger")
    return redirect(url_for("profile.edit_profile"))


def _show_recovery_codes(codes: list[str]):
    # Render plaintext directly, never in the database, URL, flash or session.
    response = make_response(render_template("profile/recovery_codes.html", recovery_codes=codes))
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@profile_bp.route("/profile/2fa/recovery-codes", methods=["GET", "POST"])
@login_required
def recovery_codes():
    if not current_user.has_two_factor_enabled:
        flash("Enable two-factor authentication first.", "warning")
        return redirect(url_for("profile.edit_profile"))

    form = TwoFactorCodeForm()
    error = None
    status = 200
    if form.validate_on_submit():
        codes = two_factor_service.regenerate_recovery_codes(current_user, form.code.data)
        if codes is not None:
            return _show_recovery_codes(codes)
        error = "Invalid code. Your existing recovery codes have not changed."
        status = 400
    return render_template("profile/recovery_codes.html", form=form, error=error), status
