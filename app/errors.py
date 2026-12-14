class AppError(Exception):
    """Expected, client-facing error. Rendered as the standard error envelope."""

    def __init__(self, code: str, message: str, status_code: int = 400,
                 details: list[dict] | None = None, headers: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or []
        self.headers = headers or {}
