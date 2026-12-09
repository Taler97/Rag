"""OCR 端口：扫描件页面图 → 文本。

为什么单独一个端口而不是写死在解析器里：

- 部署形态决定引擎。私有化/自建要求数据不出域 → 本地 RapidOCR；
  SaaS 或小机器（连入库都在同一台）→ 云 OCR 按页计费更省算力。
- 两种引擎的差别只在"图进文本出"这一步，版面重建仍由解析器负责。

默认只实现本地引擎；云引擎留骨架，接之前必须显式开启并接受"扫描件出域"。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # numpy 由 [ocr] extra 带入，不在核心依赖里
    import numpy as np

#: 端口名 -> 说明，供 CLI 校验与文档引用。
OCR_PROVIDERS: dict[str, str] = {
    "rapidocr": "本地 RapidOCR（onnxruntime，无 GPU 依赖，约 1s/页）",
    "cloud": "云 OCR（阿里/百度/腾讯；扫描件会发送到第三方，需显式开启）",
}


class OcrError(RuntimeError):
    """OCR 不可用或识别失败。"""


class OcrEngine(Protocol):
    name: str
    #: 是否需要把图片发到第三方（用于文档与告警，不参与业务逻辑）。
    sends_data_offsite: bool

    def recognize(self, image: np.ndarray) -> str:
        """输入 BGR 图像数组，返回识别出的文本（按阅读顺序拼接）。"""


class RapidOcrEngine:
    """本地 RapidOCR；模型随包分发，首次调用即可用，不需要下载。"""

    name = "rapidocr"
    sends_data_offsite = False

    def __init__(self) -> None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:  # pragma: no cover - 依赖缺失路径
            raise OcrError(
                'OCR 需要额外依赖：pip install "tracerag[ocr]"'
            ) from exc
        self._engine = RapidOCR()

    def recognize(self, image: np.ndarray) -> str:
        result, _elapsed = self._engine(image)
        if not result:
            return ""
        # result 每项是 [box, text, score]；按行框的 y 中心排序还原阅读顺序
        def _center_y(item: object) -> float:
            box = item[0]  # type: ignore[index]
            ys = [point[1] for point in box]
            return sum(ys) / len(ys)

        ordered = sorted(result, key=_center_y)
        return "\n".join(str(item[1]).strip() for item in ordered if str(item[1]).strip())


class CloudOcrEngine:
    """云 OCR 骨架。

    接之前要想清楚两件事，所以这里只留接口、不实现：

    1. **数据出域**：扫描件正文会发给第三方，与"私有知识库"的定位冲突；
    2. **计费**：按页/次计价（阿里高精 0.225 元/次起、百度标准包约 0.005 元/次、
       腾讯通用印刷体 0.15 元/次起），且部分失败调用也计费。

    实现时建议：只在 ``--ocr-provider cloud`` 且配置了密钥时启用；
    ``sends_data_offsite`` 保持 True，让上层能提示用户。
    """

    name = "cloud"
    sends_data_offsite = True

    def __init__(self, provider: str = "", **_: object) -> None:
        raise OcrError(
            "云 OCR 尚未实现。若要接入，需要先决定：厂商、密钥管理、"
            "以及是否接受扫描件正文离开本机。本地引擎用 --ocr-provider rapidocr。"
        )

    def recognize(self, image: np.ndarray) -> str:  # pragma: no cover - 骨架
        raise OcrError("云 OCR 尚未实现")


def build_ocr_engine(provider: str = "rapidocr") -> OcrEngine:
    if provider == "rapidocr":
        return RapidOcrEngine()
    if provider == "cloud":
        return CloudOcrEngine()
    raise OcrError(f"未知的 OCR provider: {provider}；可选：{sorted(OCR_PROVIDERS)}")


__all__ = [
    "OCR_PROVIDERS",
    "CloudOcrEngine",
    "OcrEngine",
    "OcrError",
    "RapidOcrEngine",
    "build_ocr_engine",
]
