"""The errors this library raises itself.

A request that fails after its retries -- a refused connection, a timeout, a
status EPREL keeps answering with -- is not wrapped: it comes out as the
``requests`` exception that reports it.
"""

from __future__ import annotations


class EprelError(Exception):
    """Base of every error raised by this library itself."""


class EprelAuthenticationError(EprelError):
    """No API key where one is needed, or EPREL refused it (401, 403)."""


class EprelResponseError(EprelError):
    """EPREL answered with something it should not: no JSON object, no product
    group, or no endpoint where one was expected."""


class QrError(EprelError):
    """An image yields no registration number: it cannot be read, holds no QR
    code, or none of its QR codes holds a number."""
