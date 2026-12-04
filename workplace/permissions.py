from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def can_view(user, model):
    app, name = model.split(".")
    return user.has_perm(f"{app}.view_{name}") or user.has_perm(f"{app}.change_{name}")


def can_upload_photos(user, model):
    app, name = model.split(".")
    return (can_view(user, model) and can_view(user, "photos.photo")
            and user.has_perm(f"{app}.change_{name}")
            and user.has_perm("photos.add_photo") and user.has_perm("photos.add_photolink"))


def require_access(*models, action=None):
    def decorate(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not all(can_view(request.user, model) for model in models):
                raise PermissionDenied
            if action and not request.user.has_perm(action):
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapped
    return decorate
