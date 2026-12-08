<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
      <p class="filters-note">{{ t('restocking.filtersNote') }}</p>
    </div>

    <div v-if="loadError" class="error" role="alert">{{ t('restocking.loadError') }}</div>
    <div v-else-if="!preview" class="loading">{{ t('common.loading') }}</div>

    <!-- Stays mounted during reloads and reload failures so the slider is never lost -->
    <template v-if="preview">
      <div class="card">
        <div class="card-header">
          <label class="card-title" for="restocking-budget">{{ t('restocking.budget') }}</label>
          <output class="budget-amount" for="restocking-budget">{{ formatMoney(budget) }}</output>
        </div>
        <input
          id="restocking-budget"
          class="budget-slider"
          type="range"
          min="0"
          step="100"
          :max="sliderMax"
          :value="budget"
          :aria-valuetext="formatMoney(budget)"
          :disabled="submitting"
          @input="onBudgetInput"
        />
        <div class="slider-range">
          <span>{{ formatMoney(0) }}</span>
          <span>{{ formatMoney(sliderMax) }}</span>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.orderTotal') }}</div>
          <div class="stat-value">{{ formatMoney(preview.total_cost) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remaining') }}</div>
          <div class="stat-value">{{ formatMoney(preview.remaining_budget) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.longestLeadTime') }}</div>
          <div class="stat-value">{{ t('orders.daysCount', { days: preview.max_lead_time_days }) }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendations') }}</h3>
        </div>
        <div v-if="preview.items.length === 0" class="loading">{{ t('common.noData') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.item') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th>{{ t('restocking.table.currentDemand') }}</th>
                <th>{{ t('restocking.table.forecastDemand') }}</th>
                <th>{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.lineTotal') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
                <th>{{ t('restocking.table.funding') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in preview.items" :key="item.sku">
                <td>
                  <strong>{{ translateProductName(item.name) }}</strong>
                  <div class="item-sku">{{ item.sku }}</div>
                </td>
                <td>
                  <span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span>
                </td>
                <td>{{ item.current_demand }}</td>
                <td>{{ item.forecasted_demand }}</td>
                <td><strong>{{ item.recommended_quantity }}</strong> / {{ item.gap_quantity }}</td>
                <td>{{ formatMoney(item.unit_cost) }}</td>
                <td><strong>{{ formatMoney(item.line_total) }}</strong></td>
                <td>{{ t('orders.daysCount', { days: item.lead_time_days }) }}</td>
                <td>
                  <span :class="['badge', getFunding(item).badge]">
                    {{ t(`restocking.funding.${getFunding(item).key}`) }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="order-actions">
        <button type="button" class="place-order" :disabled="!canSubmit" @click="placeOrder">
          {{ submitting ? t('restocking.placing') : t('restocking.placeOrder') }}
        </button>
        <span v-if="!isStale && !hasFundedItems" class="hint">{{ t('restocking.nothingFunded') }}</span>
      </div>

      <div v-if="submitError" class="error" role="alert">{{ t('restocking.submitError') }}</div>
      <div v-if="submittedOrder" class="success-message" role="status">
        <span>{{ t('restocking.orderPlaced', { orderNumber: submittedOrder.order_number }) }}</span>
        <router-link to="/orders">{{ t('restocking.viewOrders') }}</router-link>
      </div>
    </template>
  </div>
</template>

<script>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrencyWithDecimals } from '../utils/currency'

const DEFAULT_BUDGET = 5000
// The slider maximum is rounded up to a multiple of this
const MAX_ROUNDING = 500
const DEBOUNCE_MS = 250

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, translateProductName } = useI18n()

    const budget = ref(DEFAULT_BUDGET)
    const sliderMax = ref(null)
    const preview = ref(null)
    // Budget that produced the displayed preview; this is what gets submitted
    const previewBudget = ref(null)
    const pending = ref(false)
    const loadError = ref(false)
    const submitting = ref(false)
    const submitError = ref(false)
    const submittedOrder = ref(null)

    let debounceTimer = null
    // Only the response matching the latest id is applied (guards against out-of-order replies)
    let latestRequestId = 0

    const loadPreview = async () => {
      const requestId = ++latestRequestId
      const requestedBudget = budget.value
      pending.value = true
      try {
        const data = await api.getRestockingRecommendations(requestedBudget)
        if (requestId !== latestRequestId) return

        // The slider is rendered only once a preview exists, so max must be set first,
        // otherwise the browser would clamp the value against its default max of 100
        if (sliderMax.value === null) {
          sliderMax.value = Math.ceil(data.total_required_cost / MAX_ROUNDING) * MAX_ROUNDING
          if (budget.value > sliderMax.value) {
            // Default exceeds what is needed: clamp and fetch the matching preview
            budget.value = sliderMax.value
            await loadPreview()
            return
          }
        }

        preview.value = data
        previewBudget.value = requestedBudget
        loadError.value = false
        pending.value = false
      } catch (err) {
        if (requestId !== latestRequestId) return
        console.error('Failed to load restocking recommendations:', err)
        loadError.value = true
        pending.value = false
      }
    }

    const onBudgetInput = (event) => {
      budget.value = Number(event.target.value)
      submittedOrder.value = null
      submitError.value = false
      loadError.value = false
      pending.value = true
      // Invalidate any in-flight request right away, not only when the debounce fires
      latestRequestId++
      clearTimeout(debounceTimer)
      debounceTimer = setTimeout(loadPreview, DEBOUNCE_MS)
    }

    const isStale = computed(() =>
      pending.value || loadError.value || budget.value !== previewBudget.value
    )

    const hasFundedItems = computed(() =>
      Boolean(preview.value?.items.some(item => item.recommended_quantity > 0))
    )

    const canSubmit = computed(() =>
      !isStale.value &&
      !submitting.value &&
      !submittedOrder.value &&
      previewBudget.value > 0 &&
      hasFundedItems.value
    )

    const placeOrder = async () => {
      if (!canSubmit.value) return
      submitting.value = true
      submitError.value = false
      try {
        submittedOrder.value = await api.createRestockingOrder(previewBudget.value)
      } catch (err) {
        console.error('Failed to place restocking order:', err)
        submitError.value = true
      } finally {
        submitting.value = false
      }
    }

    const getFunding = (item) => {
      if (item.recommended_quantity <= 0) return { key: 'none', badge: 'danger' }
      if (item.recommended_quantity < item.gap_quantity) return { key: 'partial', badge: 'warning' }
      return { key: 'full', badge: 'success' }
    }

    const formatMoney = (amount) => formatCurrencyWithDecimals(amount, currentCurrency.value, 2)

    onMounted(loadPreview)

    onBeforeUnmount(() => {
      clearTimeout(debounceTimer)
      latestRequestId++
    })

    return {
      t,
      translateProductName,
      budget,
      sliderMax,
      preview,
      loadError,
      submitting,
      submitError,
      submittedOrder,
      isStale,
      hasFundedItems,
      canSubmit,
      onBudgetInput,
      placeOrder,
      getFunding,
      formatMoney
    }
  }
}
</script>

<style scoped>
.filters-note {
  margin-top: 0.25rem;
  font-style: italic;
}

.budget-amount {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-slider {
  width: 100%;
  accent-color: #2563eb;
  cursor: pointer;
}

.budget-slider:disabled {
  cursor: not-allowed;
}

.slider-range {
  display: flex;
  justify-content: space-between;
  color: #64748b;
  font-size: 0.813rem;
}

.item-sku {
  color: #64748b;
  font-size: 0.75rem;
}

.order-actions {
  display: flex;
  align-items: center;
  gap: 1rem;
}

.place-order {
  background: #2563eb;
  color: white;
  border: none;
  border-radius: 6px;
  padding: 0.625rem 1.5rem;
  font-size: 0.938rem;
  font-weight: 600;
  cursor: pointer;
}

.place-order:hover:not(:disabled) {
  background: #1d4ed8;
}

.place-order:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.hint {
  color: #64748b;
  font-size: 0.875rem;
}

.success-message {
  display: flex;
  gap: 0.75rem;
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
  color: #065f46;
  padding: 1rem;
  border-radius: 8px;
  margin: 1rem 0;
  font-size: 0.938rem;
}

.success-message a {
  color: #2563eb;
  font-weight: 600;
}
</style>
