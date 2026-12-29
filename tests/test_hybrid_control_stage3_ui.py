"""第三阶段前端契约测试：三模式矩阵、人工审批队列、主力出货雷达与主题适配。"""

from __future__ import annotations

from tests.conftest import load_frontend_bundle_text


def test_hybrid_control_ui_anchors_and_actions_present():
    bundle = load_frontend_bundle_text()

    # 1. HTML 结构锚点
    for dom_id in (
        "hybrid-approval-badge",
        "hybrid-approval-count",
        "v3-hybrid-control-card",
        "v3-approvals-panel",
        "v3-approvals-list",
        "v3-distribution-radar-card",
        "v3-distribution-radar-list",
        "v3-onchain-symbol",
    ):
        assert dom_id in bundle, f"缺少前端锚点: {dom_id}"

    # 2. JS 交互控制器与 REST/WS 联调路径
    for symbol in (
        "syncV3HybridControlFromWS",
        "openHybridApprovalsPanel",
        "loadV3HybridControl",
        "setHybridActionMode",
        "approveHybridItem",
        "rejectHybridItem",
        "submitOnchainAlert",
        "/api/approvals",
        "/api/hybrid_control/config",
        "/api/distribution_radar/onchain_alert",
    ):
        assert symbol in bundle, f"缺少前端交互函数或路径: {symbol}"

    # 3. CSS 卡片、红绿灯及亮色主题适配
    for css_token in (
        ".v3-approval-badge",
        ".v3-approval-card",
        ".v3-traffic-pill.green",
        ".v3-traffic-pill.yellow",
        ".v3-traffic-pill.red",
        "body.theme-light .v3-approval-badge",
        "body.theme-light .v3-approval-card",
    ):
        assert css_token in bundle, f"缺少前端样式契约: {css_token}"
