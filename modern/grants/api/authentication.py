"""Bearer token authentication for the REST API."""

import secrets
from datetime import timedelta

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from grants.models import ApiToken, hash_api_token

TOKEN_PREFIX = "tola"
LAST_USED_REFRESH = timedelta(minutes=1)


class ApiTokenAuthentication(BaseAuthentication):
    """Authenticates `Authorization: Bearer tola_<prefix>_<secret>` headers."""

    def authenticate(self, request: object) -> tuple[object, ApiToken] | None:
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != b"bearer":
            return None
        if len(parts) != 2:
            raise AuthenticationFailed("Malformed Authorization header.")
        try:
            raw = parts[1].decode("ascii")
        except UnicodeDecodeError as exc:
            raise AuthenticationFailed("Malformed Authorization header.") from exc
        segments = raw.split("_", 2)
        if len(segments) != 3 or segments[0] != TOKEN_PREFIX or len(segments[1]) != 8:
            raise AuthenticationFailed("Invalid API token.")
        token = ApiToken.objects.select_related("user").filter(prefix=segments[1]).first()
        if token is None or not secrets.compare_digest(token.token_hash, hash_api_token(raw)):
            raise AuthenticationFailed("Invalid API token.")
        if not token.user.is_active:
            raise AuthenticationFailed("User inactive or deleted.")
        now = timezone.now()
        if token.last_used_at is None or now - token.last_used_at > LAST_USED_REFRESH:
            ApiToken.objects.filter(pk=token.pk).update(last_used_at=now)
            token.last_used_at = now
        return token.user, token

    def authenticate_header(self, request: object) -> str:
        return 'Bearer realm="api"'
