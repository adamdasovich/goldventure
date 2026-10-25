"""
Custom middleware for JWT authentication in WebSocket connections.
"""

from urllib.parse import parse_qs
from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from rest_framework_simplejwt.tokens import AccessToken
from rest_framework_simplejwt.exceptions import TokenError, InvalidToken
import logging

User = get_user_model()
logger = logging.getLogger(__name__)


@database_sync_to_async
def get_user_from_token(token_string):
    """
    Decode JWT token and return the user.
    """
    try:
        # Decode the token
        access_token = AccessToken(token_string)
        user_id = access_token['user_id']

        # Fetch the user
        user = User.objects.get(id=user_id)

        # Check if user is active (prevents deleted/disabled users from accessing)
        if not user.is_active:
            logger.warning(f"JWT Auth: User {user_id} is inactive")
            return AnonymousUser()

        logger.info(f"JWT Auth: User {user.id} ({user.username}) authenticated via token")
        return user
    except (TokenError, InvalidToken) as e:
        logger.warning(f"JWT Auth: Invalid token - {str(e)}")
        return AnonymousUser()
    except User.DoesNotExist:
        logger.warning(f"JWT Auth: User not found for token")
        return AnonymousUser()
    except Exception as e:
        logger.error(f"JWT Auth: Unexpected error - {str(e)}")
        return AnonymousUser()


class JWTAuthMiddleware(BaseMiddleware):
    """
    Custom middleware to authenticate WebSocket connections using JWT tokens.

    The token arrives as the second WebSocket subprotocol, the client opening
    `new WebSocket(url, ['jwt', token])`; the consumer echoes `jwt` in its
    accept() or the browser closes the socket. The older `?token=` query
    form still works for clients not yet updated, but it put the JWT in
    nginx's access log (audit 2026-10-24), so those `/ws/` locations log
    nothing and the form is logged here as deprecated.
    """

    @staticmethod
    def _token_from_subprotocols(scope):
        subprotocols = scope.get('subprotocols') or []
        if len(subprotocols) >= 2 and subprotocols[0] == 'jwt' and subprotocols[1]:
            return subprotocols[1]
        return None

    async def __call__(self, scope, receive, send):
        token = self._token_from_subprotocols(scope)
        if not token:
            query_string = scope.get('query_string', b'').decode()
            query_params = parse_qs(query_string)
            token = query_params.get('token', [None])[0]
            if token:
                logger.info(
                    "JWT Auth: token taken from the ?token= query string (deprecated; "
                    "send it as the ['jwt', token] subprotocol) for %s",
                    scope.get('path', ''),
                )

        if token:
            # Authenticate user from JWT token
            scope['user'] = await get_user_from_token(token)
        else:
            # No token provided
            scope['user'] = AnonymousUser()
            logger.warning("JWT Auth: No token provided in WebSocket connection")

        return await super().__call__(scope, receive, send)


def JWTAuthMiddlewareStack(inner):
    """
    Helper function to wrap the WebSocket application with JWT authentication.
    """
    return JWTAuthMiddleware(inner)
