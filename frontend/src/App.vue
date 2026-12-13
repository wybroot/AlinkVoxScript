<script setup lang="ts">
import { NConfigProvider, NMessageProvider, zhCN, dateZhCN } from 'naive-ui'
</script>
<template>
  <NConfigProvider :locale="zhCN" :date-locale="dateZhCN">
    <NMessageProvider><RouterView /></NMessageProvider>
  </NConfigProvider>
</template>
<style>
:root {
  font-family: system-ui, 'PingFang SC', sans-serif;
  color: #20303b;
  background: #f3f6f8;
}
body {
  margin: 0;
}
* {
  box-sizing: border-box;
}
a {
  color: #117b65;
  text-decoration: none;
}
a:hover {
  text-decoration: underline;
}
main {
  max-width: 1040px;
  margin: 0 auto;
  padding: 28px 28px 80px;
}
.auth-page {
  max-width: 460px;
  margin: 10vh auto;
}
h1 {
  font-size: 27px;
  margin: 0 0 8px;
  overflow-wrap: anywhere;
}
p {
  line-height: 1.7;
}
.muted {
  color: #687986;
  font-size: 14px;
}
.error {
  color: #b3293d;
}
.workbench-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  border-bottom: 1px solid #dbe3e7;
  padding-bottom: 24px;
  margin-bottom: 36px;
}
.brand {
  font-size: 25px;
  font-weight: 700;
  color: #174c43;
}
.brand span {
  font-size: 12px;
  font-weight: 400;
  color: #687986;
  margin-left: 8px;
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
    padding: 20px 16px 48px;
  }
  .brand span {
    display: none;
  }
  .account {
    font-size: 12px;
  }
  .workbench-header {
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
