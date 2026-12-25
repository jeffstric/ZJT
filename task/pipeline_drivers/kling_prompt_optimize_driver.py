"""可灵 4.5 Preview 提交前镜头提示词优化；失败时回退原文，不阻断出片。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from config.constant import (
    KLING_PROMPT_MODE_MULTI_REFERENCE,
    KLING_PROMPT_OPTIMIZE_MAX_IMAGES,
    KLING_PROMPT_OPTIMIZE_MAX_TOKENS,
    KLING_PROMPT_OPTIMIZE_TEMPERATURE,
    KLING_PROMPT_OPTIMIZE_TIMEOUT,
    H3_PROMPT_OPTIMIZE_VARIANT_FL2VA,
    H3_PROMPT_OPTIMIZE_VARIANT_REF2VA,
)
from model import AITool, PipelineStep
from task.pipeline_drivers.base_pipeline_driver import BasePipelineDriver
from task.pipeline_drivers.h3_prompt_optimize_driver import H3PromptOptimizePipelineDriver
from task.pipeline_drivers.h3_prompt_optimize_util import (
    collect_h3_optimize_image_data_urls,
    strip_leading_json_object,
)
from task.pipeline_drivers.kling_prompt_optimize_util import (
    KLING_PROMPT_SYSTEM_PROMPT,
    build_kling_optimize_user_content,
    build_kling_prompt_context,
    kling_prompt_image_urls,
    merge_kling_prompt_extra_config,
    strip_kling_prompt_fences,
    validate_kling_optimized_prompt,
)


class KlingPromptOptimizePipelineDriver(BasePipelineDriver):
    def __init__(self):
        super().__init__("kling_prompt_optimize")

    async def execute(self, step: PipelineStep, ai_tool: AITool) -> Dict[str, Any]:
        params = step.get_params_dict()
        original = str(
            params.get("original_prompt")
            if params.get("original_prompt") is not None else (ai_tool.prompt or "")
        )
        context = params.get("context")
        if not isinstance(context, dict):
            context = build_kling_prompt_context(ai_tool)
        try:
            duration = float(params.get("duration") if params.get("duration") is not None else (ai_tool.duration or 5))
        except (TypeError, ValueError):
            duration = 5.0

        image_variant = (
            H3_PROMPT_OPTIMIZE_VARIANT_REF2VA
            if context.get("mode") == KLING_PROMPT_MODE_MULTI_REFERENCE
            else H3_PROMPT_OPTIMIZE_VARIANT_FL2VA
        )
        image_source = ai_tool
        if context.get("mode") == KLING_PROMPT_MODE_MULTI_REFERENCE:
            image_source = SimpleNamespace(
                reference_images=kling_prompt_image_urls(ai_tool),
                image_path=None,
            )
        image_data_urls = await asyncio.to_thread(
            collect_h3_optimize_image_data_urls, image_source, image_variant
        )
        image_data_urls = image_data_urls[:KLING_PROMPT_OPTIMIZE_MAX_IMAGES]
        optimized, fallback, error = await self._optimize(
            original, duration, context, params, image_data_urls
        )
        result_data = {
            "original_prompt": original,
            "optimized_prompt": optimized,
            "context": context,
            "fallback": fallback,
            "used_reference_images": len(image_data_urls),
            "error": error,
        }
        try:
            from model import AIToolsModel
            extra = merge_kling_prompt_extra_config(
                getattr(ai_tool, "extra_config", None),
                original_prompt=original,
                optimized_prompt=optimized,
                context=context,
                fallback=fallback,
                used_reference_images=len(image_data_urls),
            )
            await asyncio.to_thread(
                AIToolsModel.update_only_fields,
                ai_tool.id,
                prompt=optimized,
                extra_config=extra,
            )
        except Exception as exc:
            self.logger.warning("Failed to persist Kling optimized prompt on ai_tool %s: %s", ai_tool.id, exc)
        return {"success": True, "result_data": result_data}

    async def _optimize(
        self,
        original: str,
        duration: float,
        context: Dict[str, Any],
        step_params: Dict[str, Any],
        image_data_urls: Optional[List[str]] = None,
    ) -> Tuple[str, bool, Optional[str]]:
        last_error = None
        for _ in range(2):
            try:
                raw = await self._call_llm(original, duration, context, step_params, image_data_urls)
                cleaned = strip_leading_json_object(strip_kling_prompt_fences(raw))
                if validate_kling_optimized_prompt(cleaned, context):
                    return cleaned, False, None
                last_error = "optimized prompt failed material reference check"
            except Exception as exc:
                last_error = str(exc)
                self.logger.warning("Kling prompt optimize attempt failed: %s", exc)
        self.logger.warning("Kling prompt optimize fallback to original: %s", last_error)
        return original, True, last_error

    async def _call_llm(
        self,
        original: str,
        duration: float,
        context: Dict[str, Any],
        step_params: Dict[str, Any],
        image_data_urls: Optional[List[str]] = None,
    ) -> str:
        images = [str(url) for url in (image_data_urls or []) if url]
        model, vendor_id = await asyncio.to_thread(
            H3PromptOptimizePipelineDriver.resolve_h3_optimize_model,
            step_params,
            bool(images),
            "kling_prompt_optimize_model",
            "kling_prompt_optimize_vendor_id",
        )
        if not model and images:
            images = []
            model, vendor_id = await asyncio.to_thread(
                H3PromptOptimizePipelineDriver.resolve_h3_optimize_model,
                step_params,
                False,
                "kling_prompt_optimize_model",
                "kling_prompt_optimize_vendor_id",
            )
        if not model:
            raise RuntimeError("no llm configured for Kling prompt optimize (all candidates missing api_key)")

        messages = [
            {"role": "system", "content": KLING_PROMPT_SYSTEM_PROMPT},
            {"role": "user", "content": build_kling_optimize_user_content(
                original, duration, context, image_data_urls=images,
            )},
        ]

        def _invoke():
            from llm.llm_client_factory import get_llm_client
            llm_client = get_llm_client(model, vendor_id=vendor_id)
            return llm_client.call_api(
                model=model,
                messages=messages,
                temperature=KLING_PROMPT_OPTIMIZE_TEMPERATURE,
                max_tokens=KLING_PROMPT_OPTIMIZE_MAX_TOKENS,
                request_timeout=KLING_PROMPT_OPTIMIZE_TIMEOUT,
            )

        response = await asyncio.wait_for(
            asyncio.to_thread(_invoke),
            timeout=KLING_PROMPT_OPTIMIZE_TIMEOUT,
        )
        if not response or not getattr(response, "choices", None):
            raise RuntimeError("LLM returned empty response")
        content = response.choices[0].message.content
        if not content or not str(content).strip():
            raise RuntimeError("LLM returned empty content")
        return str(content)
