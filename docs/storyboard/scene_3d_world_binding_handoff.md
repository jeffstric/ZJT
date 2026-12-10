# 移交提示词:实施「场景级 3D 生成侧世界绑定 + 取景『至少一人可见』不变量」

> 使用方式:把本文件全文作为提示词发给实施智能体(新会话)。
>
> ⚠️ **2026-11-25 修订**:下表 P0-B 的救援口径已被
> [scene_3d_world_binding_design.md](scene_3d_world_binding_design.md) §2.2.1 取代——
> 救援停止条件从「躯干可见数 ≥1」改为「至少一人完整入画」(`covered_actor_count`)、
> 进救援的条件改为「空景」(无躯干可见且无人完整入画)、后退不越过挡视线的
> 布景体块(墙)、过远推进受完整入画保护。本文件仅作历史移交记录,**不要再按
> 下表口径实施**。

---

你是本项目(G:\code\comfyui_server3,一个 FastAPI + three.js 的剧本分镜生产系统)的实施智能体。
请完整实施一份已定稿的设计方案,不得改设计、不得缩水、不得顺手重构无关代码。

## 第一步:必读材料(按序,全部读完再动手)

1. `AGENTS.md`(项目全部红线,逐条遵守;全程请说中文)
2. `docs/storyboard/scene_3d_world_binding_design.md`(**唯一需求真源**,含三层根因证据、
   P0-P2 改动设计、实施红线、测试与真机清单)
3. 背景文档(按需查阅):
   - `docs/storyboard/location_3d_space_design.md`(§8 生成契约、决策点#5「空则上提/非空则复用」)
   - `docs/storyboard/spatial_3d_preview_design.md`(§11 取景守卫)

## 第二步:按序实施(每项完成后立即自测再进下一项)

| 序 | 内容 | 主要文件 |
|---|---|---|
| P0-A | 生成侧世界注入:segment_context 注入 `location_worlds` + 提示词「权威布景世界」小节(禁止重摆布景/站位机位落在世界地面内/门=墙段缺口/setAnchor 禁写/照片降级为材质参考)+ 分解剥离兼容「无布景可剥」路径 | `services/script_split_engine.py`(_build_segment_context 约 :2600-2668)、`llm/script_parser.py`(:568 静态条款不动,上下文块 :647-670 / :2254-2256)、`api/storyboard.py`(分解 :893-1066) |
| P0-B | 取景守卫「0 人可见」救援:新增 `visible_actor_count`(躯干点 y=1.1 无余量,与前端 cameraSeesActors 同公式并注明两侧同步义务);OTS/全员贴机位分支前先探可见数,≥1 维持现状,==0 进救援:贴肩者(<0.8m)剔除出 band,剩余走 aimed+后退,**触顶(SHOT_TYPE_MAX_DIST)后不停止,继续后退到可见数 ≥1 或 FRAMING_MAX_EYE_DIST**;仍 0 可见 → target 对准最近角色质心重探;诊断 `framing_visibility_relaxed`(warning)/`framing_no_actor_in_frame`(error) | `services/storyboard_spatial/three_framing.py` |
| P1-C | 发布整链终检:step_publish 结构硬门禁后、build_storyboard_scenes_from_parsed_script 前对 final_result 全链重放 repair_code_sequence+repair_framing_sequence(幂等零 LLM,to_thread) | `services/script_split_engine.py`(:1995/:2100/:2166) |
| P1-D | 诊断可见性:分解 shot_diagnostics 写进每镜 `prompt_json['location_diagnostics']` + 逐条 logger.info(现状两处皆无,scene 792 实测无此键) | `api/storyboard.py`(:944/:1214+) |
| P1-E | 世界一致性校验(warning 起步,fail-open,只诊断不改坐标):`location_stage_conflict`(world 已存在仍写 makeStage, error)/`location_actor_out_of_bounds`/`location_camera_outside_world` | `api/storyboard.py` 分解循环 |
| P2-F | 道具 makeProp 回收注入:发布时从各段 checkpoint(ScriptSplitSegmentModel.get_parsed_result)重建 PropBuildRegistry,对链上「moveProp 引用但无 makeProp 定义」的道具在其首次引用镜注入 makeProp;**先核实 build 数据源可获得性**,按核实结果选完整注入或降级仅诊断,结论写进报告 | `services/storyboard_spatial/prop_build_registry.py`、发布链路 |

## 实施红线(违反任何一条即返工)

1. **既有拍板语义不许动**(设计文档 §3 全文):部分覆盖保留(:466-484)不动;OTS 贴肩豁免不动——
   只有「整镜 0 人可见」才救援;构图指令 screen_side 0.35m 半宽口径不动;「非空则复用」不动
   (不覆盖用户手编世界);首拆「发明→上提」契约不变;预览只诊断不改机位;成片景别由
   shot_type 文字决定,守卫放宽后退不影响它。
2. `test_ots_all_foreground_fail_open` 按设计**翻转预期**(changed=True,注释记录取舍
   「宁破坏贴肩构图不出空景」);`test_ots_foreground_does_not_trigger_reposition` 预期**不变**。
3. AGENTS.md 全部规则:非阻塞(异步函数内禁同步 DB/requests,DB 读放 to_thread)、
   常量进 `config/constant.py`/`config/unified_config.py`(阈值类可参照
   `config/three_scene_constants.py` 惯例建独立常量文件)、功能改动同步 docs、
   超时红线(R4/R6/R7)、本次**无表结构变更、无迁移脚本**。
4. 静态 `THREE_SCENE_CODE_REQUIREMENTS` 文本不改——「禁止重摆布景」等新规则走上下文块,
   并显式声明对注入场景优先于首镜摆布景条款;未注入场景行为与现状完全一致。
5. 不要重启生产服务(端口 13003,PID 会变)、不重拆、不清任何数据、不动 scene 796 存量、
   不 push、不提交(改完本地待用户验收)。
6. 遇到现状与设计文档冲突(如行号漂移、函数已重构):**停下,在报告里写明冲突点**,不要自行改设计。

## 测试要求(设计文档 §4 逐条)

- 新增用例全部落地(含用分镜5 真实数字做的回归夹具:两角色 (-0.15,0.1)/(2.0,1.0),
  原始机位 eye(-0.6,1.55,2.6)→(0.8,1.3,0.5) fov45,断言守卫最终机位 `visible_actor_count ≥ 1`);
- 回归面:`tests/services/test_storyboard_spatial_three_framing.py`、
  `test_storyboard_spatial_space_review.py`、`test_storyboard_spatial_three_code.py`、
  `tests/llm/test_script_parser_scene_ref.py` 相关面全过;
- 前端零改动;若 vitest 有受影响断言需在报告说明。
- 判定标准:新旧失败集合 diff 一致(本机存在与代码无关的存量失败,见 git 历史/记忆),
  不是无脑全绿。

## 交付物(全部完成后一次性汇报)

1. 代码 + 测试(本地未提交);
2. 文档同步:`location_3d_space_design.md` §8/§8.1、`spatial_3d_preview_design.md` §11、
   设计文档逐节标注实施状态;
3. 实施报告:每项(P0-A…P2-F)的落地说明、P2-F 数据源核实结论、测试运行结果
   (通过数/失败数/与存量失败的 diff)、遗留与风险;
4. **真机验证清单**原样转交用户执行(设计文档 §5,含「重启服务后由用户重拆验证」——
   你不做真机验证,只把清单和重启提醒交给用户)。
