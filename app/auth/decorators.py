"""Role-based access control decorators for protected routes."""

from functools import wraps

from flask import abort
from flask_login import current_user

from app.extensions import login_manager


def role_required(*allowed_roles: str):
    """Require an authenticated user whose role is in allowed_roles."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return login_manager.unauthorized()
            if current_user.role not in allowed_roles:
                abort(403)
            return view_func(*args, **kwargs)

        return wrapped

    return decorator
