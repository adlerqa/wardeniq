from fastapi import HTTPException


def api_error(status, code, message, headers=None, **extra):
    """Raise an error with the body the API contract promises."""
    detail = {"error": code, "message": message, **extra}
    raise HTTPException(status_code=status, detail=detail, headers=headers)
