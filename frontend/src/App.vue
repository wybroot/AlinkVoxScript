<script setup lang="ts">
import { NConfigProvider, NMessageProvider, zhCN, dateZhCN } from 'naive-ui'
</script>
<template>
  <NConfigProvider :locale="zhCN" :date-locale="dateZhCN">
    <NMessageProvider><RouterView /></NMessageProvider>
  </NConfigProvider>
</template>
<style>
body {
  margin: 0;
  background: #f4f6f8;
  color: #172b3a;
  font-family: system-ui, sans-serif;
}
main {
  max-width: 960px;
  margin: 8vh auto;
  padding: 24px;
}
</style>
