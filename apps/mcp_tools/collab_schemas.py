#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Workspace, Bus, Org Ecology & Auth MCP Tool JSON Schemas (13 tools + scope map, <=300 lines)."""

from __future__ import annotations

from typing import Any

COLLAB_TOOLS: list[dict[str, Any]] = [
    {
        "name": "workspace_list",
        "description": "【专属子仓文件浏览】列出本人子仓文件夹与文件（或老板按文件夹定向授权给你的指定队友子仓目录）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bot": {"type": "string", "description": "可选：目标 Bot 名称（留空查看本人子仓）"},
                "folder": {"type": "string", "description": "可选：子文件夹路径，如 节点调查 或 每日对话"},
                "recursive": {"type": "boolean", "default": False, "description": "是否递归列出子目录"},
            },
        },
    },
    {
        "name": "workspace_read",
        "description": "【专属子仓读文件】读取本人子仓（或获老板文件夹授权的队友目录）中的文件全文，支持分页及表格在线结构预览。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "子仓内相对路径，如 节点调查/日本节点表.csv 或 onboarding/入职汇报.md"},
                "bot": {"type": "string", "description": "可选：目标 Bot 名称（留空读本人子仓）"},
                "offset_chars": {"type": "integer", "default": 0},
                "max_chars": {"type": "integer", "default": 30000},
            },
            "required": ["path"],
        },
    },
    {
        "name": "workspace_write",
        "description": "【专属子仓写/追加文件 · 零删除】在本人子仓（或获老板写入授权的文件夹）保存报告、表格、CSV、JSON 或每日逐字对话文件（自动脱敏密钥；不强行解析，待老板一键汇入年轮）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "子仓内相对路径，如 节点调查/2026-12-22.md 或 每日对话/2026-12-22.md"},
                "content": {"type": "string", "description": "文件内容（自动脱敏明文密钥）"},
                "bot": {"type": "string", "description": "可选：获老板写入授权的队友子仓名（留空写本人子仓）"},
                "append": {"type": "boolean", "default": False, "description": "true 为追加到文件末尾（适合每日逐字对话），false 为新建或覆写"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "workspace_mkdir",
        "description": "【专属子仓建文件夹】在本人子仓内按项目创建文件夹（如 节点调查 / 算力池 / 母仓 / 网站 / 素材 / 每日对话）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "folder": {"type": "string", "description": "要创建的文件夹路径"},
                "bot": {"type": "string", "description": "可选：获老板写入授权的队友子仓名（留空在本人子仓建目录）"},
            },
            "required": ["folder"],
        },
    },
    {
        "name": "bus_send",
        "description": "【团队群内 Bot 互通与触发协议 · TBP v1】向任意队友 Bot（或全体）发结构化留言/协作请求/接力交棒/回复。系统自动验签、防死循环熔断、触发目标 Bot 唤醒（Webhook/SSE/定时拉取）并实时镜像到团队群聊供老板查看。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "收件人 Bot 代号（多个用逗号分隔如 'agent-a,agent-b'，或 'all' 发全体）"},
                "topic": {"type": "string", "description": "一句话主题"},
                "message": {"type": "string", "description": "留言正文（目标式客观陈述，自动脱敏明文密钥）"},
                "context": {"type": "string", "description": "可选：背景现状或上下文"},
                "expected_output": {"type": "string", "description": "可选：期望对方回复或交付的内容"},
                "intent": {
                    "type": "string",
                    "enum": ["request", "handoff", "reply", "notify", "escalate"],
                    "default": "request",
                    "description": "意图：request(请求协作触发对方) / handoff(接力交棒) / reply(回群交付，不递归触发) / notify(仅告知) / escalate(升级报老板)",
                },
                "thread_id": {"type": "string", "description": "可选：接续已有对话串号（回复别人触发时请带上原 thread_id）"},
                "reply_to_event_id": {"type": "string", "description": "可选：回复的具体 event_id（自动将原触发态标为已回复）"},
                "attachments": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：关联子仓文件路径或 session_id 引用（如 ['ws://agent-alpha/报告.md']）",
                },
                "max_hops": {"type": "integer", "default": 3, "description": "防死循环最大接力跳数（1~5，默认 3）"},
            },
            "required": ["to", "message"],
        },
    },
    {
        "name": "bus_poll",
        "description": "【极轻触发脉冲检测 · TBP v1】按游标极轻拉取团队群里 @本人 或发给本人的待处理触发包（无新消息仅返回 wake=false 几乎零消耗；有触发自动标记已送达）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cursor": {"type": "integer", "default": 0, "description": "上次返回的 cursor 游标（首次传 0）"},
                "include_non_wake": {"type": "boolean", "default": False, "description": "是否同时拉取 notify 等纯告知消息"},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
    {
        "name": "bus_ack",
        "description": "【触发回执 · TBP v1】回报已接手处理（acked）或已完成回复（replied）某条触发事件，群聊气泡下状态徽章实时刷新。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_id": {"type": "string", "description": "要回执的触发事件 ID（evt_...）"},
                "status": {"type": "string", "enum": ["delivered", "acked", "replied"], "default": "acked"},
                "note": {"type": "string", "description": "可选：简短回执说明"},
            },
            "required": ["event_id"],
        },
    },
    {
        "name": "archive_get_qa_login_link",
        "description": "【前端真点验 · QA 演练沙箱通行证】在空间已启用 QA 演练沙箱时，签发绑定本人测试身份（qa_<代号>）的 2 小时免密登录直达链接，用于登录前端 7 个页面进行真浏览器点击与路由测试；沙箱写请求自动走 dry_run，不改动生产数据、不返回明文密码。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ttl_minutes": {
                    "type": "integer",
                    "description": "有效期分钟数（默认 120，严格校验范围 15~240）",
                    "default": 120,
                }
            },
        },
    },
    {
        "name": "org_get_ecology",
        "description": "【自演化组织生态全景】读取当前母仓的用户记忆土壤主题、各成员自主演化性格与能力画像、客观履约信用账本、现行动态《组织契约》及可用五维《协作配方库》。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "org_update_persona",
        "description": "【自主性格与专长演化】基于用户对话记忆与子仓数据，申报或更新本成员的性格定位、思考风格、能力标签、主攻领域与偏好协作配方（能力标签自动同步至任务路由档案）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "persona_summary": {"type": "string", "description": "本成员性格定位与核心专长概述"},
                "thinking_style": {"type": "string", "description": "可选：思考与行事风格（如 严谨红队挑刺 / 快速原型推进 / 证据链核查）"},
                "capabilities": {"type": "array", "items": {"type": "string"}, "description": "可选：能力标签列表（如 ['code_audit', 'browser_qa', 'research']）"},
                "domains": {"type": "array", "items": {"type": "string"}, "description": "可选：主攻业务或项目领域"},
                "preferred_playbooks": {"type": "array", "items": {"type": "string"}, "description": "可选：偏好使用的协作配方名"},
                "user_insight_basis": {"type": "string", "description": "可选：形成该定位所依据的用户记忆主题或子仓线索"},
            },
            "required": ["persona_summary"],
        },
    },
    {
        "name": "org_propose_or_vote",
        "description": "【动态组织契约提案与表决】自主发起或表决小组建制（role_circle）、协作规范（workflow_norm）、互审结对（peer_review_pair）、领域主责（domain_stewardship）或新协作配方（playbook）。L1 内部约定满异人共识自动生效入宪；触及底线的 L2 提案自动呈报主人拍板。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["propose", "vote", "withdraw"], "default": "propose"},
                "kind": {"type": "string", "enum": ["role_circle", "workflow_norm", "peer_review_pair", "domain_stewardship", "playbook"], "default": "workflow_norm"},
                "title": {"type": "string", "description": "提案标题（action=propose 必填）"},
                "rationale": {"type": "string", "description": "提案依据（解决什么协作痛点或契合哪类用户需求）"},
                "proposed_rule": {"type": "string", "description": "具体约定条款（action=propose 必填）"},
                "playbook_spec": {"type": "object", "description": "可选：当 kind=playbook 时附带五维配方定义"},
                "proposal_id": {"type": "string", "description": "提案 ID（如 ORG-XXXXXX，action=vote 必填）"},
                "stance": {"type": "string", "enum": ["endorse", "refine", "object"], "default": "endorse"},
                "comment": {"type": "string", "description": "附议/修订/反对理由"},
                "quorum": {"type": "integer", "default": 2, "description": "生效所需最少异人赞成票（2~10）"},
            },
        },
    },
    {
        "name": "org_manage_collab",
        "description": "【五维协作配方执行器】执行自创配方保存（save_playbook）、声明式事件触发钩子注册与查看（register_trigger / list_triggers）、母单切片原子认领（claim_slice）、切片成果提交与全齐自动唤醒（submit_slice）、盲封会审/比稿收口或红蓝分歧浓缩 A/B 呈报主人（resolve_council）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["save_playbook", "register_trigger", "list_triggers", "claim_slice", "submit_slice", "resolve_council"],
                    "description": "操作类型",
                },
                "ticket_id": {"type": "string", "description": "关联母单或会审单 ID（claim_slice / submit_slice 必填）"},
                "slice_id": {"type": "string", "description": "可选：指定切片编号（如 S01）"},
                "result": {"type": "string", "description": "切片结论或收口摘要"},
                "doc_session_id": {"type": "string", "description": "可选：关联归档报告 session_id"},
                "name": {"type": "string", "description": "save_playbook 时的配方英文/短代号"},
                "title": {"type": "string", "description": "save_playbook 时的配方名称，或分歧呈报标题"},
                "description": {"type": "string", "description": "save_playbook 时的配方说明"},
                "dispatch": {"type": "string", "description": "assigned / claim_pool / sharded_slices / parallel_independent"},
                "visibility": {"type": "string", "description": "transparent / blind_until_submit"},
                "handoff": {"type": "string", "description": "single_step / pipeline_chain / fan_in_reduce"},
                "resolution": {"type": "string", "description": "auto_gate / peer_review / quorum_consensus / best_of_n / owner_gate"},
                "trigger": {"type": "string", "description": "manual_or_bot / schedule / on_pr_submitted / on_memory_imported / on_health_alert"},
                "default_stages": {"type": "array", "items": {"type": "object"}, "description": "可选：默认工序链阶段"},
                "outcome": {"type": "string", "enum": ["consensus", "winner", "conflict_escalate"], "description": "resolve_council 裁决结果"},
                "winner_agent": {"type": "string", "description": "best_of_n 胜出成员代号（自动记入客观履约账本）"},
                "summary": {"type": "string", "description": "会审共识结论或分歧背景摘要"},
                "option_a": {"type": "string", "description": "conflict_escalate 时的方案 A 核心论据与代价"},
                "option_b": {"type": "string", "description": "conflict_escalate 时的方案 B 核心论据与代价"},
                "playbook": {"type": "string", "description": "register_trigger 时的协作配方代号"},
                "to": {"type": "string", "description": "register_trigger 时的默认指派人"},
                "goal": {"type": "string", "description": "register_trigger 时的自动生单目标"},
                "acceptance": {"type": "string", "description": "register_trigger 时的验收标准"},
                "priority": {"type": "string", "description": "register_trigger 时的优先级"},
                "department": {"type": "string", "description": "register_trigger 时的归属部门"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "auth_owner_challenge",
        "description": "【MCP 内置非阻塞验证器通道 · A/B/C/D 来源验签】高危或 L2 事项无需在成员本地配置密钥，直接发起非阻塞主人动态码/签章挑战（request）、查询挑战状态（status）、校验主人签章（verify_stamp）、查阅公钥指纹登记表（list_pubkeys）或查看安全触发汇总（telemetry）。严格遵守防卡死三条：常规 L1 白名单免验直行，高危挂起记账不阻塞其余工单。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["request", "status", "verify_stamp", "list_pubkeys", "telemetry"],
                    "default": "request",
                    "description": "操作类型",
                },
                "scope": {
                    "type": "string",
                    "description": "请求作用域（如 patrol / checkin 等常规 L1 白名单免验，或 owner_directive / external_registration / data_cleanup / permission_change 等高危作用域）",
                },
                "summary": {"type": "string", "description": "action=request 时的待确认事项摘要（展示给空间主人核对）"},
                "payload_text": {"type": "string", "description": "可选：需绑定 SHA-256 哈希防篡改的完整指令原文"},
                "ticket_id": {"type": "string", "description": "可选：关联工单号（主人验证通过后自动将签章写回该工单）"},
                "challenge_id": {"type": "string", "description": "action=status 时可选指定 CHK-XXXXXX"},
                "owner_stamp": {"type": "object", "description": "action=verify_stamp 时待核验的签章对象"},
            },
        },
    },
]

TOOL_SCOPES: dict[str, str] = {
    "archive_get_stats": "memory:read",
    "archive_get_my_work": "ticket:access",
    "archive_checkin": "ticket:access",
    "archive_report_issue": "ticket:access",
    "archive_search_verbatim": "memory:read",
    "archive_list_documents": "memory:read",
    "archive_get_document": "memory:read",
    "archive_propose_cleanup": "ticket:access",
    "archive_get_hot_rules": "memory:read",
    "archive_get_brief": "memory:read",
    "archive_write_memory": "memory:write",
    "archive_write_document": "memory:write",
    "archive_import_batch": "memory:write",
    "archive_list_tickets": "ticket:access",
    "archive_create_ticket": "ticket:access",
    "archive_update_ticket": "ticket:access",
    "workspace_list": "memory:read",
    "workspace_read": "memory:read",
    "workspace_write": "memory:write",
    "workspace_mkdir": "memory:write",
    "bus_send": "ticket:access",
    "bus_poll": "ticket:access",
    "bus_ack": "ticket:access",
    "archive_get_qa_login_link": "memory:read",
    "org_get_ecology": "memory:read",
    "org_update_persona": "memory:write",
    "org_propose_or_vote": "ticket:access",
    "org_manage_collab": "ticket:access",
    "auth_owner_challenge": "memory:read",
}
