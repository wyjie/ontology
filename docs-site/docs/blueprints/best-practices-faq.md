# 最佳实践与高频排错 FAQ

本页总结了租户在落地建模、动作编排、检索调优与系统集成过程中的最佳实践 Checklist 与常见报错排查指南。

---

## 一、上线前建模 Checklist

1. **编码规范**：所有 `ObjectType`、`LinkType`、`ActionType` 的 `code` 是否均为小写 `snake_case`？`LinkType` 是否清晰体现方向（`source_verb_target`）？
2. **描述完整**：每个类型、动作及关键字段是否填写了清晰的 `description`？（它们直接决定 AI Agent 的推理与调工具准确率。）
3. **外部主键 `external_id`**：需要被 Webhook 或周期脚本同步的实体，是否规划了全局唯一的业务编号格式（如 `REQ_2501`、`DEV_ZHANGWEI`）？
4. **基数方向核验**：所有 `one_to_many` 关系是否均满足 **「1 个 `source` → 多个 `target`」**？
5. **状态机策略**：需接受外部系统同步的对象是否将 `state_config.mode` 设为 `warn`，以免上游跳状态导致同步中断？
6. **审批与选人**：需要人工确认或改派对象的 `ActionType` 是否开启了 `require_approval: true`，并为引用字段配好了 `ref_object_type_code`？
7. **向量字段精简**：`embedding_config.fields` 是否只保留了高语义区分度的描述类字段？

---

## 二、高频排错 FAQ

### Q1：创建关系边时报错「目标对象已存在该一对多关系」怎么办？
**原因**：`one_to_many` 限制每个 `target` 最多只能被 1 个 `source` 指向。常见有两种情况：
1. **建模型时起终点配反了**：例如把 `bug → developer` 配成了 `one_to_many`。应将 `developer` 设为 `source`、`bug` 设为 `target`。
2. **业务上是合法的「换绑」场景**（如把缺陷改派给另一名开发、把房源换给另一名经纪人）：不要直接用 `create_link`，而应：
   - 在 `ActionType` 中使用 **`replace_link`**；
   - 或在入站 Webhook 的 `link_rules` 中勾选 **`replace_existing: true`**。

---

### Q2：执行 `ActionType` 报错 `动作模板引用了未定义参数: 'xxx'`
**排查顺序**：
1. 检查 `operations` 里的占位符拼写是否与 `input_schema[].name` 完全一致（区分大小写）；
2. 若引用了前面步骤的输出（如 `` `{{step_0.object_id}}` ``），确认下标从 `0` 开始且该步骤确实输出该字段（例如 `create_link` 输出的是 `link_id`，而不是 `object_id`）；
3. 若该入参是可选字段，请确保它已在 `input_schema` 中显式声明（`required: false`），并配合 `create_link` 的 `skip_if_empty: true` 使用。

---

### Q3：修改 `ObjectType.embedding_config` 后，为什么语义检索效果没有立刻变化？
**原因**：修改 `ObjectType` 元模型仅对之后新建/更新的实例生效，不会阻塞式重算历史存量数据。  
**解决**：调用 `POST /api/ontology/embeddings/sync` 并传入 `object_type_code` 与 `force_rebuild: true`，即可按最新配置批量重算 `embedding_text` 并重建向量。

---

### Q4：本体语义搜索结果里的百分比都在 `45% ~ 55%` 左右，是不是不准？
**不是故障**。前端展示的百分比是 `text-embedding-v4` 原始 1024 维向量的余弦相似度 `(1 - cosine_distance) * 100%`。稠密向量模型在中文同领域的原始相似度本来就集中在 `0.45 ~ 0.70` 区间。  
**优化手段**：
- 在 `embedding_config.fields` 中剔除邮箱、工号、纯编号等非语义噪声字段后重建向量；
- 检索时传入合适的 `min_score`（如 `0.38`）并结合 `property_filters` 精准过滤；
- 若检索对象是长文本规范/PRD/错误码，优先存入 **知识库** 并使用 `search_mode: "hybrid"`（向量 + `pg_trgm` 关键词 RRF 融合）。

---

### Q5：审批时我把 AI 推荐的开发人员改派成了别人，系统真的按改派后的人落库了吗？
**是的**。点击批准提交 `edited_params` 后，平台会先将审批人修改的字段覆盖合并进实际执行参数再落库，并将 `effective_params` 与 `approver_modified_params`（含自动解析出的变更前/后实体名称）回传给大模型，确保数据库图谱边与 AI 最终总结 100% 一致。

---

### Q6：知识文档上传后一直停在 `queued` / `embedding` 或变为 `failed`？
**排查步骤**：
1. 在控制台「知识库 → 文档详情」查看具体 `error_message`；
2. 若使用内置解析器（`DOC_PARSER_BASE_URL` 留空），仅直接支持 **MD / TXT**，且需要正确配置 `EMBEDDING_API_KEY` 与 `EMBEDDING_BASE_URL` 完成分块向量化；
3. 若需解析 **DOCX / PDF**，请确认已配置外部文档解析服务 `DOC_PARSER_BASE_URL` 且该服务能正常回调 `POST /api/internal/knowledge/documents/{doc_id}/parsed`；
4. 修复环境后点击 **「重新解析」**（`POST /api/knowledge/documents/{id}/reparse`）即可幂等重跑。

---

### Q7：发布 Workflow 新版本后，之前还没审批的挂起单会不会报错？
**不会**。平台在每次 `publish` 时都会将画布冻结为一条不可变的 `WorkflowVersion` 记录，每个 `WorkflowRun` 都会锁定启动时的 `workflow_version_id`。即使后续修改草稿并发布了 `v2`、`v3`，旧的待审批单在恢复时仍严格使用原 `v1` 冻结图结构继续执行。
