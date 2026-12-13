<script setup lang="ts">
import { AudioLines } from '@lucide/vue'
</script>
<template>
  <span class="wordmark"
    ><i><AudioLines :size="26" :stroke-width="2.5" /></i>声笺
    <small>AlinkVoxScript</small></span
  >
</template>
<style scoped>
.wordmark {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-weight: 720;
  font-size: 23px;
  color: #112f40;
  white-space: nowrap;
  line-height: 1;
}
i {
  background: #086c75;
  width: 38px;
  height: 38px;
  border-radius: 11px;
  display: grid;
  place-items: center;
  color: white;
}
small {
  font-size: 14px;
  font-weight: 520;
  color: #526873;
  border-left: 1px solid #bccdd1;
  padding: 1px 0 1px 11px;
}
@media (max-width: 650px) {
  .workbench-header small {
    display: none;
  }
}
</style>
