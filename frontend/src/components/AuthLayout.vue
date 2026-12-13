<script setup lang="ts">
import VoxBrand from './VoxBrand.vue'
</script>
<template>
  <main class="auth-page">
    <div class="scene">
      <VoxBrand />
      <div class="wave" aria-hidden="true">
        <i
          v-for="n in 83"
          :key="n"
          :style="{
            height:
              4 +
              Math.pow(Math.sin(n * 0.61), 2) *
                (45 + 33 * Math.sin(n * 0.19)) *
                Math.sin((n / 84) * Math.PI) +
              '%',
          }"
        />
      </div>
    </div>
    <section class="auth-pane">
      <div class="credentials"><slot /></div>
    </section>
  </main>
</template>
<style>
.auth-page {
  display: grid;
  grid-template-columns: 51% minmax(0, 1fr);
  min-height: 100vh;
  min-height: 100svh;
  max-width: none;
  margin: 0;
  background: white;
  padding: 0;
}
.scene {
  position: relative;
  background: #d5eff2 url('../views/resonance.webp') center 46% / cover
    no-repeat;
  padding: 48px 9%;
}
.scene .wordmark small {
  color: #205064;
  border-color: #528294;
}
.wave {
  position: absolute;
  left: 12%;
  right: 12%;
  bottom: 14%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 1%;
  height: 14%;
  color: white;
}
.wave i {
  width: 3px;
  flex-shrink: 1;
  border-radius: 4px;
  background: currentColor;
  opacity: 0.85;
  min-height: 3px;
}
.wave::before,
.wave::after {
  content: '';
  height: 1px;
  background: #ffffff90;
  flex: 1;
}
.auth-pane {
  display: grid;
  place-items: center;
  padding: 56px 40px;
}
.credentials {
  width: min(100%, 380px);
  min-width: 0;
}
.credentials h1 {
  font-size: 32px;
  font-weight: 680;
  line-height: 1.35;
  margin: 0 0 10px;
}
.credentials h1 + p {
  font-size: 15px;
  color: #687885;
  margin: 0 0 36px;
}
.credentials .n-form-item-label {
  font-weight: 550;
  padding-bottom: 9px;
}
.credentials .n-input {
  --n-height: 48px !important;
  --n-padding-left: 15px !important;
  --n-padding-right: 15px !important;
  font-size: 16px;
}
.credentials .n-input__prefix {
  color: #70858d;
  margin-right: 10px;
}
.credentials .n-button--primary-type {
  margin-top: 12px;
  width: 100%;
  height: 48px;
  font-size: 16px;
  font-weight: 600;
}
.credentials .n-button--primary-type svg {
  margin-left: 10px;
}
.credentials .n-button--primary-type.n-button--disabled {
  opacity: 0.84;
}
.credentials .n-button--quaternary-type {
  display: flex;
  margin: 14px auto;
}
.credentials .error {
  font-size: 14px;
  margin: 0 0 12px;
}
@media (max-width: 760px) {
  .auth-page {
    grid-template-columns: 100%;
    grid-template-rows: clamp(160px, 30svh, 280px) 1fr;
  }
  .scene {
    padding: 24px 7%;
    background-position: 50% 35%;
  }
  .scene .wordmark {
    font-size: 21px;
  }
  .scene .wordmark small {
    display: none;
  }
  .wave {
    display: none;
  }
  .auth-pane {
    padding: 42px 26px;
    align-items: start;
  }
  .credentials h1 {
    font-size: 27px;
  }
  .credentials h1 + p {
    margin-bottom: 26px;
  }
}
</style>
