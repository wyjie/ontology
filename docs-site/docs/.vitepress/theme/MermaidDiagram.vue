<script setup lang="ts">
import { useData } from "vitepress";
import { onMounted, ref, watch } from "vue";

const props = defineProps<{
  code: string;
}>();

const { isDark } = useData();
const svg = ref("");
const errorMsg = ref("");
const uid = `mmd-${Math.random().toString(36).slice(2, 10)}`;

let renderSeq = 0;

async function renderDiagram() {
  if (typeof window === "undefined") return;
  const seq = ++renderSeq;
  try {
    errorMsg.value = "";
    const decoded = decodeURIComponent(props.code);
    const mod = await import("mermaid/dist/mermaid.esm.min.mjs");
    const mermaid = mod.default;
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: "loose",
      theme: isDark.value ? "dark" : "neutral",
      fontFamily: "inherit",
    });
    const result = await mermaid.render(`${uid}-${seq}`, decoded);
    if (seq === renderSeq) {
      svg.value = result.svg;
    }
  } catch (err) {
    if (seq === renderSeq) {
      errorMsg.value = err instanceof Error ? err.message : String(err);
    }
  }
}

onMounted(() => {
  void renderDiagram();
});

watch(isDark, () => {
  void renderDiagram();
});
</script>

<template>
  <div class="mermaid-diagram">
    <div v-if="errorMsg" class="mermaid-error">
      Mermaid 图表渲染失败：{{ errorMsg }}
    </div>
    <div v-else-if="svg" class="mermaid-svg" v-html="svg" />
    <div v-else class="mermaid-loading">图表加载中...</div>
  </div>
</template>

<style scoped>
.mermaid-svg :deep(svg) {
  max-width: 100%;
  height: auto;
  margin: 0 auto;
}
.mermaid-loading {
  font-size: 12px;
  color: var(--vp-c-text-2);
  padding: 1rem 0;
}
.mermaid-error {
  font-size: 12px;
  color: var(--vp-c-danger-1);
  text-align: left;
  white-space: pre-wrap;
}
</style>
