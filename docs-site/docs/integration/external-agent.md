# 租户自有应用与外部 Agent 接入实战

企业本体平台的一个重要设计理念是 **「本体居中、应用解耦」**：租户不仅可以在平台内置 Web 控制台工作，还可以基于公开 HTTP API 构建完全独立的自有桌面端、Web 应用或垂直领域 Agent，让自有应用只负责领域执行（如本地浏览器自动化、IDE 插件、硬件采集），而把**知识沉淀、图谱定责、缺陷治理与审批流**统一交回本体平台。

本页以一个典型的 **自动化测试 Agent（基于 Playwright 的独立桌面端或 CLI 工具）** 为蓝本，完整拆解租户自有 Agent 应用的标准接入范式。

---

## 1. 整体协作架构

```mermaid
flowchart LR
    subgraph TenantApp["租户自有应用（如独立测试 Agent / IDE 插件 / CI 机器人）"]
        UI["租户专属交互界面"]
        LOOP["自有 Agent Loop\n(直连租户自选 LLM)"]
        EXEC["本地域执行器\n(Playwright / CLI / 本地代码)"]
        UI <--> LOOP <--> EXEC
    end

    subgraph Platform["企业本体平台（仅通过公开 API 交互）"]
        SVC["Ontology Service (:8080)\n1. JWT 登录\n2. 拉取 test_case 与关联需求\n3. 拉取已发布 Workflow 与审批选项"]
        RT["Agent Runtime (:8081)\n4. 触发 test_failure_to_bug\n5. 审批恢复 / 改派开发"]
    end

    LOOP -- "公开 REST API" --> SVC
    UI -- "公开 REST API" --> RT
```

::: tip 零入侵边界
租户自有应用**不依赖平台内部数据库、不共享平台内部密钥**，所有数据交互严格走公开接口与租户用户 JWT，可独立部署、独立选型大模型。
:::

---

## 2. 五步标准接入链路（附真实接口调用）

### 第 1 步：租户账号鉴权
调用 `POST /api/auth/login` 获取 JWT，再调用 `POST /api/auth/me` 获取当前登录人信息与 `tenant_id`。

### 第 2 步：拉取业务任务与图谱上下文
例如测试 Agent 需要拉取租户下的全部测试用例及各自归属的需求：
1. 调用 `GET /api/ontology/objects?object_type_code=test_case&page_size=100` 拉取全部用例；
2. 对用例调用 `GET /api/ontology/graph/{test_case_id}?depth=1&direction=in`，拿回上游挂载的 `requirement` 标题、需求编号与所属模块。

### 第 3 步：在租户侧执行领域 Agent Loop
租户自有 Agent 读取用例的 `preconditions`、`steps`、`expected_result`：
- 自主探查本地被测系统（DOM/接口）；
- 生成并落盘标准 Playwright `.mjs` 自动化脚本；
- 真实驱动 Chromium 执行，区分「脚本定位器问题（自动自愈重跑）」与「真实业务缺陷（保留截图与报错日志，判定 `FAIL`）」。

### 第 4 步：失败后动态触发租户已发布 Workflow
租户应用提前通过 `GET /api/workflows?status=published` 动态拉取租户内的已发布流程列表（无需把流程 ID 硬编码在客户端里）。当用例执行 `FAIL` 时，把测试证据提交给选定的流程（如 `test_failure_to_bug`）：

```bash
curl -X POST "http://127.0.0.1:8081/api/workflows/<WORKFLOW_ID>/run" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "input_data": {
      "test_case_id": "<TEST_CASE_UUID>",
      "test_case_title": "退款测试台页面三次部分退款与可退余额精准归零校验",
      "target_url": "https://staging.example.com/refund",
      "failure_summary": "第 3 笔部分退款 33.34 元被 ERR_REFUND_EXCEED_422 拦截，余额未归零",
      "repro_steps": "1. 重置测试数据；2. 依次对 ORD-20261124-001 退款 33.33 / 33.34 / 33.34 元",
      "error_log": "[ERR_REFUND_EXCEED_422] 浮点核算误差：申请 3334.0000000000005 分 > 剩余 3334 分"
    }
  }'
```

### 第 5 步：在自有应用内完成 Schema 驱动审批与改派
如果响应返回的 `status === "waiting_approval"`，响应体 `data.pending_approval` 会包含完整的 `input_schema` 与模型推荐参数 `params`：
1. 租户 UI 遍历 `input_schema`，遇到含 `ref_object_type_code` 的字段（如 `assignee_id` → `developer`），自动调用 `GET /api/ontology/objects?object_type_code=developer` 拉取候选人员下拉列表，并高亮标注 `AI 推荐` 的主责开发（张伟）；
2. 审批人在租户自己的桌面端里即可直接批准，或下拉改派给其他开发（如林晓晨），调用 `POST /api/runs/{run_id}/resume` 恢复流程；
3. 本体平台自动创建 `bug` 并在图谱中建立 `req_has_bug`、`developer_assigned_bug`、`test_case_found_bug` 三条完整溯源边，同时与本体 Web 端审批中心实时保持状态同步！
