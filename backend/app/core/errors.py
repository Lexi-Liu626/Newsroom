class AppError(Exception):
    def __init__(self, code: int, message: str, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


class NotFoundError(AppError):
    def __init__(self, message: str = "资源不存在") -> None:
        super().__init__(code=2001, message=message, http_status=404)


class ConflictError(AppError):
    def __init__(self, message: str = "当前状态不允许该操作") -> None:
        super().__init__(code=2002, message=message, http_status=409)


class BusyError(ConflictError):
    def __init__(self, message: str = "任务正在执行") -> None:
        AppError.__init__(self, code=2003, message=message, http_status=409)


class ReportStoreNotConfigured(AppError):
    def __init__(self, message: str = "报告存储未配置，无法查询核查报告") -> None:
        super().__init__(code=2004, message=message, http_status=503)
