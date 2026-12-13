<script setup lang="ts">
import { NConfigProvider, NMessageProvider, zhCN, dateZhCN } from 'naive-ui'
import { useAuthStore } from './stores/auth'
const auth = useAuthStore()
const theme = {
  common: {
    primaryColor: '#076b75',
    primaryColorHover: '#09808b',
    primaryColorPressed: '#07525e',
    primaryColorSuppl: '#09808b',
    borderRadius: '7px',
    borderColor: '#d9e2e7',
    dividerColor: '#e6ebee',
    textColorBase: '#162f40',
    textColor1: '#142d3e',
    textColor2: '#314a5a',
    textColor3: '#637887',
    fontFamily:
      'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif',
    heightMedium: '38px',
    heightLarge: '44px',
  },
  Button: { fontWeight: '500' },
  Card: { borderRadius: '8px', titleFontSizeMedium: '17px' },
}
</script>
<template>
  <NConfigProvider
    :locale="zhCN"
    :date-locale="dateZhCN"
    :theme-overrides="theme"
  >
    <NMessageProvider
      ><RouterView
        v-if="auth.session || $route.path === '/login'"
        :key="$route.name === 'live-viewer' ? $route.path : undefined"
    /></NMessageProvider>
  </NConfigProvider>
</template>
<style>
:root {
  font-family:
    Inter,
    -apple-system,
    BlinkMacSystemFont,
    'Segoe UI',
    'PingFang SC',
    'Microsoft YaHei',
    system-ui,
    sans-serif;
  color: #162f40;
  background: #f6f8fa;
  font-size: 15px;
  -webkit-font-smoothing: antialiased;
}
body {
  margin: 0;
}
* {
  box-sizing: border-box;
}
a {
  color: #076b75;
  text-decoration: none;
}
a:hover {
  text-decoration: underline;
}
main {
  max-width: 1192px;
  margin: 0 auto;
  padding: 0 36px 80px;
}
h1 {
  font-size: 26px;
  font-weight: 660;
  line-height: 1.35;
  margin: 0 0 8px;
  overflow-wrap: anywhere;
}
p {
  line-height: 1.7;
}
.muted {
  color: #627585;
  font-size: 14px;
}
.error {
  color: #b3293d;
}
.workbench-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: white;
  box-shadow: 0 0 0 100vmax white;
  clip-path: inset(0 -100vmax);
  min-height: 76px;
  margin-bottom: 32px;
}
.brand {
  display: flex;
}
.brand:hover {
  text-decoration: none;
}
.account,
.actions,
.search-bar {
  display: flex;
  align-items: center;
  gap: 12px;
}
.page-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 20px;
  margin: 20px 0;
}
.search-bar {
  margin-bottom: 20px;
  max-width: 560px;
}
.transcript-list {
  list-style: none;
  padding: 0;
  margin: 0;
}
.transcript-list li + li {
  border-top: 1px solid #e6ecef;
}
.transcript-list a {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 18px 0;
  color: inherit;
}
.transcript-list strong {
  font-size: 17px;
  overflow-wrap: anywhere;
}
.transcript-list p {
  margin: 6px 0 0;
}
.upload-dialog {
  max-width: min(540px, calc(100vw - 32px));
}
.actions {
  justify-content: flex-end;
}
.back-link {
  display: inline-block;
  margin-bottom: 6px;
}
.player-card,
.status-card {
  margin-bottom: 20px;
}
.player-card {
  position: sticky;
  top: 12px;
  z-index: 2;
}
audio {
  width: 100%;
}
.status-card button {
  margin-top: 20px;
}
.segment-list {
  list-style: none;
  padding: 0;
  margin: 0;
}
.segment-list li {
  border-left: 3px solid transparent;
  border-radius: 4px;
  scroll-margin: 190px;
}
.segment-list li.active {
  background: #e9f6f0;
  border-color: #168568;
}
.segment-list button {
  display: grid;
  grid-template-columns: 65px 1fr;
  gap: 16px;
  width: 100%;
  background: transparent;
  border: 0;
  padding: 16px;
  text-align: left;
  font: inherit;
  line-height: 1.9;
  color: inherit;
  cursor: pointer;
}
.segment-list button:disabled {
  cursor: default;
}
.segment-list button:hover {
  background: #f1f7f5;
}
.segment-list time {
  color: #5c7d73;
  font-variant-numeric: tabular-nums;
  font-size: 13px;
}
.segment-list span {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.speaker {
  display: block;
  font-size: 12px;
}
@media (max-width: 600px) {
  main {
    padding: 0 16px 48px;
  }
  .brand span {
    display: none;
  }
  .account {
    font-size: 12px;
  }
  .workbench-header {
    min-height: 64px;
    margin-bottom: 24px;
  }
  .page-heading {
    align-items: flex-start;
    flex-wrap: wrap;
  }
  h1 {
    font-size: 23px;
  }
  .segment-list button {
    grid-template-columns: 44px 1fr;
    gap: 8px;
    padding: 12px 8px;
  }
  .player-card {
    top: 0;
  }
}
</style>
