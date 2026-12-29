# Marks the writes of the attendance modules themselves in the context. A client can send any context
# key through the API, but it cannot send this object: always compare it with ``is``.
SYSTEM_TOKEN = object()
