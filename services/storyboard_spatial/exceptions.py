class StoryboardEnterpriseFeatureRequired(RuntimeError):
    """Raised when a community edition process tries to use enterprise spatial features."""

    error_code = "enterprise_only"

    def __init__(self, message: str = "效果模式仅商业版支持，请购买商业版后使用"):
        super().__init__(message)
        self.message = message


class LocationWorldGenerateError(Exception):
    """场景 3D 世界生成失败。message 可直接展示给用户；code 供前端区分；
    status_code 为接口返回码。（公共契约：企业实现在商业包内抛出，
    主仓路由捕获转 HTTP。）"""

    def __init__(self, message: str, *, code: str = "generate_failed", status_code: int = 502):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class ShotThreeSceneGenerateError(Exception):
    """分镜 3D 代码补建/重建失败。字段语义同 LocationWorldGenerateError。"""

    def __init__(self, message: str, *, code: str = "generate_failed", status_code: int = 502):
        super().__init__(message)
        self.code = code
        self.status_code = status_code
