class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def unauthorized(message: str = "请先登录") -> AppError:
    return AppError("unauthorized", message, 401)


def forbidden(message: str = "没有做这件事的权限") -> AppError:
    return AppError("forbidden", message, 403)


def not_found(message: str = "没有找到") -> AppError:
    return AppError("not_found", message, 404)


def conflict(message: str) -> AppError:
    return AppError("conflict", message, 409)


def invalid(message: str) -> AppError:
    return AppError("invalid_input", message, 400)
