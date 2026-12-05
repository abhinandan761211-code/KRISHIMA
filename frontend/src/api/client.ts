/**
 * The one place that talks to the KRISHIMA API.
 *
 * - Base path is `/api` (Vite proxies it in development; a reverse proxy maps it in
 *   production — see README).
 * - The bearer token lives in memory + localStorage and is attached here only.
 * - Errors are normalised into `ApiError` so screens can show actionable messages:
 *   `401` → session expired, `403` → role not allowed, `409` → conflict (e.g.
 *   insufficient stock / invalid status), `422` → validation.
 */
import type {
  Activity,
  ActivityCompletePayload,
  ActivityCreatePayload,
  ActivityPageType,
  ActivityView,
  HarvestLot,
  HarvestLotCreatePayload,
  HarvestLotPageType,
  HarvestSummary,
  SoilTest,
  SoilTestCreatePayload,
  SoilTestPageType,
  SoilReportTicket,
  SoilReportLink,
  FinanceEntry,
  FinanceEntryWritePayload,
  FinancePageType,
  FinanceOverviewType,
  ConfirmedPaymentsPageType,
  PurchaseRequest,
  PurchaseRequestCreatePayload,
  PurchaseRequestPage,
  PurchaseRequestUpdatePayload,
  Offer,
  OfferCreatePayload,
  OfferPageType,
  AcceptOfferResponse,
  CounterOffer,
  CounterPageType,
  CounterCreatePayload,
  CounterRespondedResponse,
  Product,
  ProductPageType,
  ProductWritePayload,
  Shop,
  ShopOrder,
  ShopOrderPageType,
  ShopOrderCreatePayload,
  ShopWritePayload,
  ShopWithProducts,
  Listing,
  ListingCreatePayload,
  ListingPage,
  ListingUpdatePayload,
  // --- Sell My Crops: buyer offers on listings, farmer counters, listing photos ---
  ListingOffer,
  ListingOfferPageType,
  ListingOfferCreatePayload,
  ListingOfferAcceptedResponse,
  ListingCounter,
  ListingCounterPageType,
  ListingCounterCreatePayload,
  ListingCounterRespondedResponse,
  ListingPhoto,
  ListingPhotoUploadTicket,
  ListingPhotoAttachPayload,
  BuyerDashboard,
  PurchasePageType,
  SpendSummary,
  MandiPrices,
  PublicFarmerProfile,
  Order,
  OrderDetail,
  OrderPage,
  OrderRequestPayload,
  // --- Phase 11: trip quotes and delivery proof ---
  DeliveryProofType,
  ProofUploadTicketType,
  QuotePageType,
  ShipmentStatusUpdatePayload,
  TripQuote,
  // --- Phase 10: manual payment tracking ---
  Payment,
  CropCycle,
  CycleUpdatePayload,
  CycleWritePayload,
  Farm,
  FarmUpdatePayload,
  FarmWithCyclesType,
  FarmWritePayload,
  ModerationStateType,
  PaymentDetailType,
  ReportAcceptedType,
  ReportPageType,
  ReportReasonValue,
  ReportReviewType,
  PaymentReviewPage,
  PaymentSubmitPayload,
  Role,
  Shipment,
  ShipmentDetailResponse,
  StorageType,
  Token,
  User,
  Warehouse,
  WarehouseBooking,
  WarehouseBookingPage,
  WarehouseDetailType,
  WarehousePage,
  BookingCreatePayload,
  WarehouseCreatePayload,
  WarehouseUpdatePayload,
  WorkerProfile,
  WorkerPage,
  WorkerProfilePayload,
  Job,
  JobPage,
  JobCreatePayload,
  JobApplication,
  JobApplicationPage,
  Equipment,
  EquipmentDetailType,
  EquipmentPage,
  EquipmentCreatePayload,
  EquipmentUpdatePayload,
  EquipmentAvailability,
  EquipmentType,
  EquipmentRental,
  EquipmentRentalPage,
  RentalCreatePayload,
  PostDetailType,
  PostPage,
  PostCreatePayload,
  PostUpdatePayload,
  UploadTicket,
  UploadVerification,
  CategoryOption,
  LanguageOption,
  VoiceDraftResponse,
  NotificationPage,
  UnreadCount,
  AccountSummary,
  PickupDetails,
  PickupDetailsPayload,
  Receipt,
  Issue,
  IssuePayload,
  Feedback,
  FeedbackPayload,
  FeedbackPageType,
  SupportFeedbackPage,
  SupportIssuePageType,
  ReviewFilter,
  TodayDashboardType,
  // --- Government Schemes MVP ---
  Scheme,
  SchemePageType,
  SchemeCoverageType,
  SavedSchemePage,
  SchemeWritePayload,
  SchemePublishResult,
  StaffScheme,
  StaffSchemePage,
  StaffRoles,
} from './types'

const BASE = '/api/v1'
const TOKEN_KEY = 'krishima.token'

export class ApiError extends Error {
  status: number
  detail: string
  code: 'expired' | 'forbidden' | 'conflict' | 'validation' | 'notfound' | 'network' | 'error'

  constructor(status: number, detail: string) {
    super(detail)
    this.status = status
    this.detail = detail
    this.code =
      status === 401
        ? 'expired'
        : status === 403
          ? 'forbidden'
          : status === 404
            ? 'notfound'
            : status === 409
              ? 'conflict'
              : status === 422
                ? 'validation'
                : status === 0
                  ? 'network'
                  : 'error'
  }

  /** True when the request may have reached the server but no reply came back. */
  get isTransportFailure(): boolean {
    return this.code === 'network' || this.status === 502 || this.status === 503 || this.status === 504
  }

  /** A message safe and useful to show the user. */
  get userMessage(): string {
    switch (this.code) {
      case 'expired':
        return 'Your session has expired. Please sign in again.'
      case 'forbidden':
        return `You don't have permission for this action. (${this.detail})`
      case 'network':
        return "Can't reach the KRISHIMA server. Check your connection and try again."
      default:
        return this.detail
    }
  }
}

let token: string | null = localStorage.getItem(TOKEN_KEY)
let onUnauthorized: (() => void) | null = null

export function setToken(next: string | null) {
  token = next
  if (next) localStorage.setItem(TOKEN_KEY, next)
  else localStorage.removeItem(TOKEN_KEY)
}

export function getToken() {
  return token
}

/** Called once when an authenticated request returns 401. */
export function setUnauthorizedHandler(fn: (() => void) | null) {
  onUnauthorized = fn
}

function extractDetail(body: unknown): string {
  if (!body || typeof body !== 'object') return 'Request failed'
  const detail = (body as { detail?: unknown }).detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    // FastAPI validation errors: [{loc: [...], msg: "..."}]
    return detail
      .map((d) => {
        const item = d as { loc?: (string | number)[]; msg?: string }
        const field = item.loc?.filter((p) => p !== 'body').join('.') ?? ''
        return field ? `${field}: ${item.msg}` : (item.msg ?? 'Invalid input')
      })
      .join('; ')
  }
  return 'Request failed'
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  // Never force JSON on a FormData body: the browser must set the multipart
  // boundary itself, and overriding it makes FastAPI reject the upload.
  if (init.body && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }
  if (token) headers.set('Authorization', `Bearer ${token}`)

  let res: Response
  try {
    res = await fetch(`${BASE}${path}`, { ...init, headers })
  } catch {
    // A dropped connection, a timeout, or an offline phone. The caller cannot know
    // whether the server processed the request, so POSTs must be retryable.
    throw new ApiError(0, 'Network error')
  }

  if (res.status === 401) {
    setToken(null)
    onUnauthorized?.()
    throw new ApiError(401, 'Session expired')
  }

  if (!res.ok) {
    let body: unknown = null
    try {
      body = await res.json()
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, extractDetail(body))
  }

  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

/**
 * A per-user idempotency key for one order request.
 *
 * Generated **once** when the request sheet opens (not per attempt) so a retry
 * after a timeout carries the same key and the server returns the original order
 * instead of creating a second one. Uses `crypto.randomUUID` when available.
 */
export function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID()
  // Fallback for older WebViews: 32 hex chars is comfortably inside 8-64.
  const cryptoApi = globalThis.crypto as Crypto | undefined
  const bytes = new Uint8Array(16)
  if (cryptoApi?.getRandomValues) cryptoApi.getRandomValues(bytes)
  else for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256)
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

const get = <T>(p: string) => request<T>(p)
const post = <T>(p: string, body?: unknown) =>
  request<T>(p, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })
const patch = <T>(p: string, body: unknown) =>
  request<T>(p, { method: 'PATCH', body: JSON.stringify(body) })
const put = <T>(p: string, body: unknown) =>
  request<T>(p, { method: 'PUT', body: JSON.stringify(body) })
const del = <T>(p: string) => request<T>(p, { method: 'DELETE' })

/**
 * Upload raw image bytes straight to a signed storage URL.
 *
 * The browser PUTs the file itself; the API never proxies the bytes. A non-2xx here is a
 * storage failure the caller must surface — the listing draft must always survive it.
 */
export async function uploadToSignedUrl(
  uploadUrl: string,
  file: Blob,
): Promise<void> {
  const res = await fetch(uploadUrl, {
    method: 'PUT',
    headers: { 'Content-Type': file.type || 'application/octet-stream' },
    body: file,
  })
  if (!res.ok) {
    throw new ApiError(res.status, 'Photo upload to storage failed')
  }
}

function qs(params: Record<string, string | number | boolean | undefined>) {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== '') sp.set(k, String(v))
  }
  const s = sp.toString()
  return s ? `?${s}` : ''
}

export const api = {
  // --- accounts ---
  register: (body: { name: string; email: string; password: string; roles: Role[] }) =>
    post<User>('/auth/register', body),
  login: (email: string, password: string) => post<Token>('/auth/login', { email, password }),
  me: () => get<User>('/users/me'),

  // --- catalogue ---
  crops: () => get<string[]>('/listings/crops'),
  districts: () => get<string[]>('/listings/districts'),

  // --- listings ---
  searchListings: (params: {
    crop?: string
    district?: string
    grade?: string
    max_price_per_kg?: string
    limit?: number
    offset?: number
  }) => get<ListingPage>(`/listings${qs(params)}`),
  myListings: (params: { include_closed?: boolean; limit?: number; offset?: number } = {}) =>
    get<ListingPage>(`/listings/mine${qs(params)}`),
  createListing: (body: ListingCreatePayload) => post<Listing>('/listings', body),
  updateListing: (id: number, body: ListingUpdatePayload) => patch<Listing>(`/listings/${id}`, body),
  closeListing: (id: number) => post<{ id: number; status: string }>(`/listings/${id}/close`),

  // --- Sell My Crops: buyer offers on a listing, farmer counters, and photos ---
  // Buyer side: submit an offer on a listing (201) or replay an identical one (200).
  sendListingOffer: (listingId: number, body: ListingOfferCreatePayload) =>
    post<ListingOffer>(`/listings/${listingId}/offers`, body),
  /** The current buyer's own offers on one listing (at most one open at a time). */
  listingOffersForListing: (listingId: number) =>
    get<ListingOfferPageType>(`/listings/${listingId}/offers`),
  myListingOffers: () => get<ListingOfferPageType>('/listing-offers/mine'),
  /** Farmer side: every offer against the farmer's own listings — the selling history. */
  receivedListingOffers: () => get<ListingOfferPageType>('/listing-offers/received'),
  withdrawListingOffer: (offerId: number) =>
    post<ListingOffer>(`/listing-offers/${offerId}/withdraw`),
  declineListingOffer: (offerId: number) =>
    post<ListingOffer>(`/listing-offers/${offerId}/decline`),
  /** Farmer accepts: creates exactly one confirmed order and reserves stock (201/200 replay). */
  acceptListingOffer: (offerId: number) =>
    post<ListingOfferAcceptedResponse>(`/listing-offers/${offerId}/accept`),
  counterListingOffer: (offerId: number, body: ListingCounterCreatePayload) =>
    post<ListingCounter>(`/listing-offers/${offerId}/counter`, body),
  listingOfferCounters: (offerId: number) =>
    get<ListingCounterPageType>(`/listing-offers/${offerId}/counters`),
  agreeListingCounter: (counterId: number) =>
    post<ListingCounterRespondedResponse>(`/listing-offers/counters/${counterId}/agree`),
  declineListingCounter: (counterId: number) =>
    post<ListingCounterRespondedResponse>(`/listing-offers/counters/${counterId}/decline`),
  withdrawListingCounter: (counterId: number) =>
    post<ListingCounter>(`/listing-offers/counters/${counterId}/withdraw`),

  // --- Sell My Crops: listing photos (private bucket, signed URLs) ---
  listingPhotos: (listingId: number) => get<ListingPhoto[]>(`/listings/${listingId}/photos`),
  listingPhotoUploadUrl: (listingId: number, mime_type: string) =>
    post<ListingPhotoUploadTicket>(`/listings/${listingId}/photos/upload-url`, { mime_type }),
  attachListingPhoto: (listingId: number, body: ListingPhotoAttachPayload) =>
    post<ListingPhoto>(`/listings/${listingId}/photos`, body),
  deleteListingPhoto: (listingId: number, photoId: number) =>
    del<void>(`/listings/${listingId}/photos/${photoId}`),

  // --- orders ---
  requestOrder: (body: OrderRequestPayload) => post<Order>('/orders', body),
  /** Request with a caller-held idempotency key; a replay returns the same order. */
  requestOrderIdempotent: (body: OrderRequestPayload, idempotencyKey: string) =>
    post<Order>('/orders', { ...body, idempotency_key: idempotencyKey }),
  myOrders: (params: { status?: string } = {}) => get<OrderPage>(`/orders/mine${qs(params)}`),
  receivedOrders: (params: { status?: string; listing_id?: number } = {}) =>
    get<OrderPage>(`/orders/received${qs(params)}`),
  orderDetail: (id: number) => get<OrderDetail>(`/orders/${id}`),
  confirmOrder: (id: number) => post<OrderDetail>(`/orders/${id}/confirm`),
  cancelOrder: (id: number) => post<OrderDetail>(`/orders/${id}/cancel`),
  assignTransporter: (id: number, transporterId: number) =>
    post<Shipment>(`/orders/${id}/shipment`, { transporter_id: transporterId }),

  // --- pickup details, receipt, issues (Phase 8A) ---
  pickupDetails: (orderId: number) => get<PickupDetails>(`/orders/${orderId}/pickup-details`),
  setPickupDetails: (orderId: number, body: PickupDetailsPayload) =>
    put<PickupDetails>(`/orders/${orderId}/pickup-details`, body),
  receipt: (orderId: number) => get<Receipt | null>(`/orders/${orderId}/receipt`),
  /** Idempotent: a repeated tap returns the one existing receipt with 200. */
  confirmReceipt: (orderId: number, note?: string | null) =>
    post<Receipt>(`/orders/${orderId}/receipt`, note ? { note } : undefined),
  /** Idempotent: an identical retry returns the same issue with 200. */
  reportIssue: (orderId: number, body: IssuePayload) =>
    post<Issue>(`/orders/${orderId}/issues`, body),
  respondToIssue: (issueId: number, response: string) =>
    post<Issue>(`/issues/${issueId}/respond`, { response }),
  closeIssue: (issueId: number) => post<Issue>(`/issues/${issueId}/close`),

  // --- manual payment tracking (Phase 10) ---
  payment: (orderId: number) => get<PaymentDetailType>(`/orders/${orderId}/payment`),
  /** Idempotent: an exact retry returns the same row with 200. */
  setDeliveryCharge: (orderId: number, deliveryCharge: string) =>
    put<Payment>(`/orders/${orderId}/payment/charge`, { delivery_charge: deliveryCharge }),
  /**
   * Idempotent on an exact retry. ``body.expected_total`` must be the total the buyer
   * is looking at; the API refuses a stale one with 409.
   */
  submitPayment: (orderId: number, body: PaymentSubmitPayload) =>
    post<Payment>(`/orders/${orderId}/payment`, {
      method: body.method,
      reference: body.reference,
      expected_total: body.expected_total ?? null,
    }),
  /** Farmer only; a repeated tap returns the first confirmation with 200. */
  confirmPayment: (orderId: number) => post<Payment>(`/orders/${orderId}/payment/confirm`),

  // --- pilot feedback and support (Phase 9) ---
  sendFeedback: (body: FeedbackPayload) => post<Feedback>('/feedback', body),
  myFeedback: (params: { limit?: number; offset?: number } = {}) =>
    get<FeedbackPageType>(`/feedback/mine${qs(params)}`),
  supportFeedback: (params: {
    review?: ReviewFilter
    screen?: string
    role?: string
    user_id?: number
    limit?: number
    offset?: number
  } = {}) => get<SupportFeedbackPage>(`/support/feedback${qs(params)}`),
  reviewFeedback: (id: number) =>
    post<{ id: number; reviewed_at: string; reviewed_by: number }>(`/support/feedback/${id}/review`),
  supportIssues: (params: { status?: string; order_id?: number; limit?: number; offset?: number } = {}) =>
    get<SupportIssuePageType>(`/support/issues${qs(params)}`),
  supportCounts: () =>
    get<{ unreviewed_feedback: number; feedback_total: number; open_issues: number; completed_orders: number }>(
      '/support/counts',
    ),
  /** Read-only: legacy payments recorded while the delivery charge was pending. */
  supportPaymentReview: () => get<PaymentReviewPage>('/support/payments/reconciliation'),

  // --- shipments ---
  myShipments: () => get<OrderPage>('/shipments/mine'),
  shipmentDetail: (id: number) => get<ShipmentDetailResponse>(`/shipments/${id}`),
  updateShipmentStatus: (id: number, body: ShipmentStatusUpdatePayload) =>
    patch<ShipmentDetailResponse>(`/shipments/${id}/status`, body),

  // --- moderation (Phase 12): moderator only, enforced by the API ---
  moderationReports: (params: { status?: string; post_id?: number; limit?: number } = {}) =>
    get<ReportPageType>(`/moderation/reports${qs(params)}`),
  dismissReport: (reportId: number) =>
    post<ReportReviewType>(`/moderation/reports/${reportId}/dismiss`),
  hidePost: (postId: number, reason?: string | null) =>
    post<ModerationStateType>(`/moderation/posts/${postId}/hide`, reason ? { reason } : {}),
  restorePost: (postId: number, reason?: string | null) =>
    post<ModerationStateType>(`/moderation/posts/${postId}/restore`, reason ? { reason } : {}),

  // --- farms and crop cycles (Phase 13) ---
  farms: () => get<Farm[]>('/farms'),
  /** Farms grouped with their crop cycles: one request for the My Crops screen. */
  farmsOverview: () => get<FarmWithCyclesType[]>('/farms/overview'),
  createFarm: (body: FarmWritePayload) => post<Farm>('/farms', body),
  updateFarm: (farmId: number, body: FarmUpdatePayload) => patch<Farm>(`/farms/${farmId}`, body),
  createCycle: (farmId: number, body: CycleWritePayload) =>
    post<CropCycle>(`/farms/${farmId}/cycles`, body),
  updateCycle: (cycleId: number, body: CycleUpdatePayload) =>
    patch<CropCycle>(`/crop-cycles/${cycleId}`, body),

  // --- crop calendar and activities (Phase 14) ---
  activities: (params: { view?: ActivityView; farm_id?: number; cycle_id?: number } = {}) =>
    get<ActivityPageType>(`/activities${qs(params)}`),
  /** "Aaj ka kaam": today + overdue, next 7 days, and sales awaiting the farmer, in one call. */
  todayDashboard: () => get<TodayDashboardType>('/activities/dashboard'),
  scheduleActivity: (body: ActivityCreatePayload) => post<Activity>('/activities', body),
  rescheduleActivity: (activityId: number, plannedDate: string) =>
    patch<Activity>(`/activities/${activityId}`, { planned_date: plannedDate }),
  completeActivity: (activityId: number, body: ActivityCompletePayload = {}) =>
    post<Activity>(`/activities/${activityId}/complete`, body),
  cancelActivity: (activityId: number) => post<Activity>(`/activities/${activityId}/cancel`),
  cycleHistory: (cycleId: number) => get<ActivityPageType>(`/crop-cycles/${cycleId}/history`),

  // --- harvest lots (Phase 15) ---
  harvestLots: (params: { cycle_id?: number } = {}) =>
    get<HarvestLotPageType>(`/harvest-lots${qs(params)}`),
  /** Total kg across the farmer's lots that is still free to list. */
  harvestSummary: () => get<HarvestSummary>('/harvest-lots/summary'),
  harvestLot: (lotId: number) => get<HarvestLot>(`/harvest-lots/${lotId}`),
  recordHarvest: (body: HarvestLotCreatePayload) => post<HarvestLot>('/harvest-lots', body),
  cycleLots: (cycleId: number) => get<HarvestLotPageType>(`/crop-cycles/${cycleId}/lots`),

  // --- soil health records (Phase 16) ---
  soilTests: (params: { farm_id?: number } = {}) => get<SoilTestPageType>(`/soil-tests${qs(params)}`),
  farmSoilTests: (farmId: number) => get<SoilTestPageType>(`/farms/${farmId}/soil-tests`),
  soilTest: (testId: number) => get<SoilTest>(`/soil-tests/${testId}`),
  addSoilTest: (body: SoilTestCreatePayload) => post<SoilTest>('/soil-tests', body),
  /** Signed upload ticket for a soil report; only issued for the caller's own test. */
  soilReportUploadUrl: (testId: number, mimeType: string) =>
    post<SoilReportTicket>(`/soil-tests/${testId}/report/upload-url`, { mime_type: mimeType }),
  /** Attach after the server verifies the stored file's size and format. */
  attachSoilReport: (testId: number, storagePath: string) =>
    post<SoilTest>(`/soil-tests/${testId}/report`, { storage_path: storagePath }),
  /** Short-lived signed link; only minted for the caller's own test. */
  soilReportLink: (testId: number) => get<SoilReportLink>(`/soil-tests/${testId}/report`),
  removeSoilReport: (testId: number) => request<SoilTest>(`/soil-tests/${testId}/report`, { method: 'DELETE' }),

  // --- farm finance (Phase 17) ---
  financeCategories: () => get<Record<string, string[]>>('/finance/categories'),
  finance: (params: { farm_id?: number; start_date?: string; end_date?: string } = {}) =>
    get<FinancePageType>(`/finance${qs(params)}`),
  financeOverview: (params: { start_date?: string; end_date?: string } = {}) =>
    get<FinanceOverviewType>(`/finance/overview${qs(params)}`),
  /** Read-only: crop orders whose payment the farmer confirmed, with a dedicated total. */
  confirmedPayments: (params: { farm_id?: number; start_date?: string; end_date?: string } = {}) =>
    get<ConfirmedPaymentsPageType>(`/finance/confirmed-payments${qs(params)}`),

  // --- purchase requests (Phase 19) ---
  browsePurchaseRequests: (params: { crop?: string; district?: string; limit?: number; offset?: number } = {}) =>
    get<PurchaseRequestPage>(`/purchase-requests${qs(params)}`),
  myPurchaseRequests: (
    params: { include_closed?: boolean; crop?: string; district?: string; limit?: number; offset?: number } = {},
  ) => get<PurchaseRequestPage>(`/purchase-requests/mine${qs(params)}`),
  purchaseRequest: (id: number) => get<PurchaseRequest>(`/purchase-requests/${id}`),
  createPurchaseRequest: (body: PurchaseRequestCreatePayload) =>
    post<PurchaseRequest>('/purchase-requests', body),
  updatePurchaseRequest: (id: number, body: PurchaseRequestUpdatePayload) =>
    patch<PurchaseRequest>(`/purchase-requests/${id}`, body),
  closePurchaseRequest: (id: number) =>
    post<{ id: number; status: string; closed_at: string }>(`/purchase-requests/${id}/close`),

  // --- Buyer Workspace ---
  buyerDashboard: (params: { date_from?: string; date_to?: string } = {}) =>
    get<BuyerDashboard>(`/buyer/dashboard${qs(params)}`),
  buyerPurchases: (
    params: { state?: 'active' | 'completed'; date_from?: string; date_to?: string; limit?: number; offset?: number } = {},
  ) => get<PurchasePageType>(`/buyer/purchases${qs(params)}`),
  buyerSpend: (params: { date_from?: string; date_to?: string } = {}) =>
    get<SpendSummary>(`/buyer/spend${qs(params)}`),
  mandiPrices: (params: { crop: string; district?: string }) =>
    get<MandiPrices>(`/buyer/mandi-prices${qs(params)}`),
  farmerPublicProfile: (farmerId: number) =>
    get<PublicFarmerProfile>(`/farmers/${farmerId}/public-profile`),

  // --- farmer offers (Phase 20) ---
  /** A retry of an identical offer returns the existing one (200) instead of a new row. */
  sendOffer: (requestId: number, body: OfferCreatePayload) =>
    post<Offer>(`/purchase-requests/${requestId}/offers`, body),
  requestOffers: (requestId: number) => get<OfferPageType>(`/purchase-requests/${requestId}/offers`),
  myOffers: () => get<OfferPageType>('/offers/mine'),
  withdrawOffer: (offerId: number) => post<Offer>(`/offers/${offerId}/withdraw`),
  declineOffer: (offerId: number) => post<Offer>(`/offers/${offerId}/decline`),
  /** Owner only. 201 on the first acceptance, 200 when retrying; both return the order. */
  acceptOffer: (offerId: number) => post<AcceptOfferResponse>(`/offers/${offerId}/accept`),

  // --- buyer counter-offers (Phase 23) ---
  /** Price-only: same quantity, a revised rate inside the request's current budget. */
  counterOffer: (offerId: number, body: CounterCreatePayload) =>
    post<CounterOffer>(`/offers/${offerId}/counter`, body),
  /** Every counter on one offer, oldest first — the negotiation history. */
  offerCounters: (offerId: number) => get<CounterPageType>(`/offers/${offerId}/counters`),
  agreeCounter: (counterId: number) =>
    post<CounterRespondedResponse>(`/counters/${counterId}/agree`),
  declineCounter: (counterId: number) =>
    post<CounterRespondedResponse>(`/counters/${counterId}/decline`),
  withdrawCounter: (counterId: number) => post<CounterOffer>(`/counters/${counterId}/withdraw`),

  // --- retailer shop and catalog (Phase 24) ---
  /** Your shop with every product, paused ones included. 404 when you have no shop yet. */
  myShop: () => get<ShopWithProducts>('/shops/mine'),
  createShop: (body: ShopWritePayload) => post<Shop>('/shops', body),
  updateShop: (shopId: number, body: ShopWritePayload) => patch<Shop>(`/shops/${shopId}`, body),
  myProducts: (params: { status?: 'published' | 'paused'; low_stock?: boolean; limit?: number; offset?: number } = {}) =>
    get<ProductPageType>(`/shop/products${qs(params)}`),
  createProduct: (body: ProductWritePayload) => post<Product>('/shop/products', body),
  updateProduct: (productId: number, body: ProductWritePayload) =>
    patch<Product>(`/shop/products/${productId}`, body),
  publishProduct: (productId: number) => post<Product>(`/shop/products/${productId}/publish`),
  pauseProduct: (productId: number) => post<Product>(`/shop/products/${productId}/pause`),
  /** Published products only, optionally one district. Zero stock is still listed. */
  catalogProducts: (params: { district?: string; limit?: number; offset?: number } = {}) =>
    get<ProductPageType>(`/catalog/products${qs(params)}`),

  // --- shop orders (Phase 25) ---
  /** Request whole units. The same idempotency key returns the original order (200). */
  requestShopOrder: (productId: number, body: ShopOrderCreatePayload) =>
    post<ShopOrder>(`/shop-orders/${productId}/request`, body),
  /** ``view`` selects which side: the orders you placed, or your shop's. */
  shopOrders: (params: { view?: 'farmer' | 'retailer'; status?: string; limit?: number } = {}) =>
    get<ShopOrderPageType>(`/shop-orders${qs(params)}`),
  confirmShopOrder: (orderId: number) => post<ShopOrder>(`/shop-orders/${orderId}/confirm`),
  declineShopOrder: (orderId: number) => post<ShopOrder>(`/shop-orders/${orderId}/decline`),
  cancelShopOrder: (orderId: number, view: 'farmer' | 'retailer') =>
    post<ShopOrder>(`/shop-orders/${orderId}/cancel${qs({ view })}`),
  collectShopOrder: (orderId: number) => post<ShopOrder>(`/shop-orders/${orderId}/collect`),
  addFinanceEntry: (farmId: number, body: FinanceEntryWritePayload) =>
    post<FinanceEntry>(`/farms/${farmId}/finance`, body),
  updateFinanceEntry: (entryId: number, body: FinanceEntryWritePayload) =>
    patch<FinanceEntry>(`/finance/${entryId}`, body),
  deleteFinanceEntry: (entryId: number) => request<void>(`/finance/${entryId}`, { method: 'DELETE' }),

  // --- trip quotes and delivery proof (Phase 11) ---
  orderQuotes: (orderId: number) => get<QuotePageType>(`/orders/${orderId}/quote`),
  /** Idempotent: the same amount while a quote is open returns it with 200. */
  submitQuote: (shipmentId: number, amount: string, note?: string | null) =>
    post<TripQuote>(`/shipments/${shipmentId}/quote`, { amount, ...(note ? { note } : {}) }),
  acceptQuote: (quoteId: number) => post<TripQuote>(`/quotes/${quoteId}/accept`),
  declineQuote: (quoteId: number) => post<TripQuote>(`/quotes/${quoteId}/decline`),
  proofUploadUrl: (shipmentId: number, mimeType: string) =>
    post<ProofUploadTicketType>(`/shipments/${shipmentId}/proof/upload-url`, { mime_type: mimeType }),
  orderProof: (orderId: number) => get<DeliveryProofType | null>(`/orders/${orderId}/proof`),

  // --- warehouses (Phase 5A) ---
  searchWarehouses: (params: { district?: string; storage_type?: StorageType; limit?: number } = {}) =>
    get<WarehousePage>(`/warehouses${qs(params)}`),
  warehouseDetail: (id: number, params: { start_date?: string; end_date?: string } = {}) =>
    get<WarehouseDetailType>(`/warehouses/${id}${qs(params)}`),
  myWarehouses: () => get<WarehousePage>('/warehouses/mine/manage'),
  createWarehouse: (body: WarehouseCreatePayload) => post<Warehouse>('/warehouses', body),
  updateWarehouse: (id: number, body: WarehouseUpdatePayload) =>
    patch<Warehouse>(`/warehouses/${id}`, body),

  // --- storage bookings ---
  requestBooking: (body: BookingCreatePayload) => post<WarehouseBooking>('/warehouse-bookings', body),
  myBookings: (params: { status?: string } = {}) =>
    get<WarehouseBookingPage>(`/warehouse-bookings/mine${qs(params)}`),
  operatorBookings: (params: { status?: string; warehouse_id?: number } = {}) =>
    get<WarehouseBookingPage>(`/warehouse-bookings/operator${qs(params)}`),
  confirmBooking: (id: number) => post<WarehouseBooking>(`/warehouse-bookings/${id}/confirm`),
  cancelBooking: (id: number) => post<WarehouseBooking>(`/warehouse-bookings/${id}/cancel`),

  // --- worker profile (Phase 5B) ---
  myWorkerProfile: () => get<WorkerProfile>('/workers/me/profile'),
  saveWorkerProfile: (body: WorkerProfilePayload) => put<WorkerProfile>('/workers/me/profile', body),
  browseWorkers: (params: { district?: string; skill?: string } = {}) =>
    get<WorkerPage>(`/workers${qs(params)}`),

  // --- jobs ---
  searchJobs: (params: { district?: string; skill?: string } = {}) => get<JobPage>(`/jobs${qs(params)}`),
  myJobs: () => get<JobPage>('/jobs/mine'),
  createJob: (body: JobCreatePayload) => post<Job>('/jobs', body),
  closeJob: (id: number) => post<Job>(`/jobs/${id}/close`),
  jobApplicants: (id: number, params: { status?: string } = {}) =>
    get<JobApplicationPage>(`/jobs/${id}/applicants${qs(params)}`),

  // --- applications ---
  applyToJob: (jobId: number, message?: string | null) =>
    post<JobApplication>(`/jobs/${jobId}/applications`, { message: message ?? null }),
  myApplications: (params: { status?: string } = {}) =>
    get<JobApplicationPage>(`/applications/mine${qs(params)}`),
  hireApplicant: (id: number) => post<JobApplication>(`/applications/${id}/hire`),
  rejectApplicant: (id: number) => post<JobApplication>(`/applications/${id}/reject`),
  withdrawApplication: (id: number) => post<JobApplication>(`/applications/${id}/withdraw`),
  cancelHire: (id: number) => post<JobApplication>(`/applications/${id}/cancel-hire`),

  // --- equipment (Phase 5C) ---
  equipmentTypes: () => get<{ types: EquipmentType[] }>('/equipment/types'),
  searchEquipment: (params: {
    equipment_type?: string
    district?: string
    start_date?: string
    end_date?: string
  } = {}) => get<EquipmentPage>(`/equipment${qs(params)}`),
  equipmentDetail: (id: number, params: { start_date?: string; end_date?: string } = {}) =>
    get<EquipmentDetailType>(`/equipment/${id}${qs(params)}`),
  myEquipment: () => get<EquipmentPage>('/equipment/mine/manage'),
  createEquipment: (body: EquipmentCreatePayload) => post<Equipment>('/equipment', body),
  updateEquipment: (id: number, body: EquipmentUpdatePayload) => patch<Equipment>(`/equipment/${id}`, body),
  equipmentCalendar: (id: number, params: { start_date?: string; end_date?: string } = {}) =>
    get<EquipmentAvailability>(`/equipment/${id}/calendar${qs(params)}`),
  requestRental: (body: RentalCreatePayload) => post<EquipmentRental>('/equipment-rentals', body),
  myRentals: (params: { status?: string } = {}) =>
    get<EquipmentRentalPage>(`/equipment-rentals/mine${qs(params)}`),
  ownerRentals: (params: { status?: string; equipment_id?: number } = {}) =>
    get<EquipmentRentalPage>(`/equipment-rentals/owner${qs(params)}`),
  confirmRental: (id: number) => post<EquipmentRental>(`/equipment-rentals/${id}/confirm`),
  cancelRental: (id: number) => post<EquipmentRental>(`/equipment-rentals/${id}/cancel`),

  // --- farming posts (Phase 5D) ---
  postCategories: () => get<CategoryOption[]>('/posts/categories'),
  postLanguages: () => get<LanguageOption[]>('/posts/languages'),
  feed: (params: { q?: string; category?: string; language?: string; kind?: string; limit?: number } = {}) =>
    get<PostPage>(`/posts${qs(params)}`),
  myPosts: (params: { status?: string } = {}) => get<PostPage>(`/posts/mine${qs(params)}`),
  /** Report a published post. A repeated report answers 200 with the same report. */
  reportPost: (postId: number, reason: ReportReasonValue, note?: string | null) =>
    post<ReportAcceptedType>(`/posts/${postId}/report`, { reason, ...(note ? { note } : {}) }),
  postDetail: (id: number, params: { preview?: boolean } = {}) =>
    get<PostDetailType>(`/posts/${id}${qs(params)}`),
  createPost: (body: PostCreatePayload) => post<PostDetailType>('/posts', body),
  updatePost: (id: number, body: PostUpdatePayload) => patch<PostDetailType>(`/posts/${id}`, body),
  publishPost: (id: number) => post<PostDetailType>(`/posts/${id}/publish`),
  unpublishPost: (id: number) => post<PostDetailType>(`/posts/${id}/unpublish`),
  videoUploadUrl: (id: number) => post<UploadTicket>(`/posts/${id}/video/upload-url`),
  verifyVideo: (id: number) => post<UploadVerification>(`/posts/${id}/video/verify`),
  playbackUrl: (id: number) => get<PostDetailType>(`/posts/${id}/playback-url`),
  photoUploadUrl: (id: number) => post<UploadTicket>(`/posts/${id}/photo/upload-url`),
  verifyPhoto: (id: number) => post<UploadVerification>(`/posts/${id}/photo/verify`),
  imageUrl: (id: number) => get<PostDetailType>(`/posts/${id}/image-url`),

  // --- notifications (Phase 7A) ---
  notifications: (params: { unread_only?: boolean; limit?: number; offset?: number } = {}) =>
    get<NotificationPage>(`/notifications${qs(params)}`),
  unreadCount: () => get<UnreadCount>('/notifications/unread-count'),
  markNotificationRead: (id: number) =>
    post<{ id: number; read_at: string | null }>(`/notifications/${id}/read`),
  markAllNotificationsRead: () => post<{ marked: number }>('/notifications/read-all'),

  // --- farmer attention counts ---
  orderCounts: () => get<{ pending: number; to_assign: number }>('/orders/received/counts'),

  // --- account directory (transporter picker) ---
  accounts: (params: { role: string; q?: string; limit?: number }) =>
    get<AccountSummary[]>(`/users/accounts${qs(params)}`),

  // --- voice-to-listing (Phase 6A) ---
  /** Send a short Hindi/Hinglish clip; returns suggestions only (creates nothing). */
  voiceListingDraft: (blob: Blob, filename = 'voice.webm') => {
    const form = new FormData()
    form.append('audio', blob, filename)
    return request<VoiceDraftResponse>('/ai/listing-draft', { method: 'POST', body: form })
  },

  // --- Government Schemes MVP ---
  /** Published schemes covering a state (and district); national + statewide included. */
  schemes: (params: { state: string; district?: string; category?: string; limit?: number; offset?: number }) =>
    get<SchemePageType>(`/schemes${qs(params)}`),
  /** States, districts and categories that have at least one published scheme. */
  schemeCoverage: () => get<SchemeCoverageType>('/schemes/coverage'),
  scheme: (id: number) => get<Scheme>(`/schemes/${id}`),
  savedSchemes: () => get<SavedSchemePage>('/saved-schemes'),
  /** Idempotent: saving twice returns the same scheme with 200 instead of a new row. */
  saveScheme: (id: number) => post<Scheme>(`/saved-schemes/${id}`),
  unsaveScheme: (id: number) =>
    request<{ scheme_id: number; removed: boolean }>(`/saved-schemes/${id}`, { method: 'DELETE' }),

  // --- Government Schemes: staff catalog management (staff only) ---
  /** Whether this account holds a staff role, read live from the database. */
  myStaffRoles: () => get<StaffRoles>('/staff/me'),
  staffSchemes: (params: { status?: string; limit?: number; offset?: number } = {}) =>
    get<StaffSchemePage>(`/staff/schemes${qs(params)}`),
  createScheme: (body: SchemeWritePayload) => post<StaffScheme>('/staff/schemes', body),
  updateScheme: (id: number, body: SchemeWritePayload) => patch<StaffScheme>(`/staff/schemes/${id}`, body),
  publishScheme: (id: number) => post<SchemePublishResult>(`/staff/schemes/${id}/publish`),
  archiveScheme: (id: number) => post<StaffScheme>(`/staff/schemes/${id}/archive`),
}

/**
 * Upload a soil report (PDF/JPEG/PNG) straight to Supabase Storage via a signed URL.
 *
 * Uses XMLHttpRequest because it reports upload progress, which the farmer sees as a
 * percentage on a slow connection. The file never passes through our API; the server
 * verifies the stored object afterwards before attaching it.
 */
export function uploadSoilReport(
  uploadUrl: string,
  file: File,
  mimeType: string,
  onProgress: (percent: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', uploadUrl, true)
    xhr.setRequestHeader('Content-Type', mimeType)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100))
    }
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new ApiError(xhr.status, `Upload failed (HTTP ${xhr.status})`))
    xhr.onerror = () => reject(new ApiError(0, 'Upload failed'))
    xhr.send(file)
  })
}

/**
 * Upload an MP4 straight to Supabase Storage using a signed URL.
 *
 * Uses XMLHttpRequest (not fetch) because it reports upload progress, which the
 * editor shows as a percentage. The file never passes through our API.
 */
export function uploadVideo(
  uploadUrl: string,
  file: File,
  onProgress: (percent: number) => void,
): Promise<void> {
  return uploadFile(uploadUrl, file, 'video/mp4', onProgress)
}

/**
 * Upload a JPEG/PNG/WebP image straight to Supabase Storage via a signed URL.
 *
 * Same progress-reporting PUT as the video path; the declared content type is the
 * image's real type (`file.type`), which the server re-checks by sniffing the bytes.
 */
export function uploadImage(
  uploadUrl: string,
  file: File,
  onProgress: (percent: number) => void,
): Promise<void> {
  return uploadFile(uploadUrl, file, file.type, onProgress)
}

/** One PUT to a signed URL, with progress. Shared by video and photo uploads. */
function uploadFile(
  uploadUrl: string,
  file: File,
  contentType: string,
  onProgress: (percent: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', uploadUrl, true)
    xhr.setRequestHeader('Content-Type', contentType)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100))
    }
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new ApiError(xhr.status, `Upload failed (HTTP ${xhr.status})`))
    xhr.onerror = () => reject(new ApiError(0, 'Upload failed'))
    xhr.send(file)
  })
}
