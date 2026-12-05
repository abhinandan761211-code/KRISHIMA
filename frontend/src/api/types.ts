/**
 * Human-facing types derived from the generated OpenAPI schema.
 *
 * `schema.d.ts` is regenerated from the live FastAPI schema (`npm run gen:api`);
 * everything here is a thin alias over it so a backend change breaks the build.
 */
import type { components, paths } from './schema'

type S = components['schemas']

export type User = S['UserRead']
export type Role = User['roles'][number]
export type Token = S['Token']

export type Listing = S['ListingRead']
export type ListingPage = S['ListingPage']
export type ListingCreatePayload = S['ListingCreate']
export type ListingUpdatePayload = S['ListingUpdate']

export type Order = S['OrderRead']
export type OrderDetail = S['OrderDetail']
export type OrderPage = S['OrderPage']
export type OrderRequestPayload = S['OrderCreate']

// --- Phase 8A: pickup details, receipt, issues ---
export type PickupDetails = S['PickupDetailsRead']
export type PickupDetailsPayload = S['PickupDetailsWrite']
export type Receipt = S['ReceiptRead']
export type Issue = S['IssueRead']
export type IssuePayload = S['IssueCreate']

// --- Phase 11: trip quotes and delivery proof ---
export type TripQuote = S['QuoteRead']
export type QuotePageType = S['QuotePage']
export type DeliveryProofType = S['ProofRead']
export type ProofUploadTicketType = S['ProofUploadTicket']
export type ShipmentStatusUpdatePayload = S['ShipmentStatusUpdate']
/** What the transporter may attach when marking a shipment delivered. */
export type DeliveryOutcome = { note?: string | null; proofPath?: string | null }
// --- Phase 10: manual payment tracking ---
export type Payment = S['PaymentRead']
export type PaymentDetailType = S['PaymentDetail']
export type PaymentSubmitPayload = S['PaymentSubmit']
export type PaymentMethod = PaymentSubmitPayload['method']
export type PaymentStatusValue = Payment['status']
/** One read-only row from the operator's payment review desk. */
export type PaymentReview = S['ReviewRow']
export type PaymentReviewPage = S['ReviewPage']
// --- Phase 9: pilot feedback and the support desk ---
export type Feedback = S['FeedbackRead']
export type FeedbackPayload = S['FeedbackCreate']
export type FeedbackPageType = S['FeedbackPage']
export type SupportFeedback = S['FeedbackSupportRead']
export type SupportFeedbackPage = S['SupportFeedbackPage']
export type SupportIssue = S['SupportIssueRead']
export type SupportIssuePageType = S['SupportIssuePage']
export type ReviewFilter = NonNullable<
  paths['/api/v1/support/feedback']['get']['parameters']['query']
>['review']
export type IssueCategory = Issue['category']
export type IssueStatusValue = Issue['status']

export type Shipment = S['ShipmentRead']
export type ShipmentDetailResponse = S['ShipmentDetail']
export type ShipmentEvent = S['ShipmentEventEntry']
export type OrderStatusEntry = S['OrderStatusEntry']

export type Warehouse = S['WarehouseRead']
export type WarehouseDetailType = S['WarehouseDetail']
export type WarehousePage = S['WarehousePage']
export type WarehouseCreatePayload = S['WarehouseCreate']
export type WarehouseUpdatePayload = S['WarehouseUpdate']
export type WarehouseAvailability = S['WarehouseAvailability']
export type OccupancyDay = S['OccupancyDay']
export type WarehouseBooking = S['BookingRead']
export type WarehouseBookingPage = S['BookingPage']
export type BookingCreatePayload = S['BookingCreate']
export type BookingStatus = WarehouseBooking['status']
export type StorageType = Warehouse['storage_type']

export type WorkerProfile = S['WorkerProfileRead']
export type WorkerPage = S['WorkerPage']
export type WorkerProfilePayload = S['WorkerProfileUpsert']
export type Job = S['JobRead']
export type JobPage = S['JobPage']
export type JobCreatePayload = S['JobCreate']
export type JobApplication = S['ApplicationRead']
export type JobApplicationPage = S['ApplicationPage']
export type ApplicationStatus = JobApplication['status']
export type JobStatus = Job['status']

export type Equipment = S['EquipmentRead']
export type EquipmentDetailType = S['EquipmentDetail']
export type EquipmentPage = S['EquipmentPage']
export type EquipmentCreatePayload = S['EquipmentCreate']
export type EquipmentUpdatePayload = S['EquipmentUpdate']
export type EquipmentAvailability = S['EquipmentAvailability']
export type BookedRange = S['BookedRange']
export type EquipmentType = Equipment['equipment_type']
export type EquipmentRental = S['RentalRead']
export type EquipmentRentalPage = S['RentalPage']
export type RentalCreatePayload = S['RentalCreate']
export type RentalStatus = EquipmentRental['status']

export type Post = S['PostRead']
export type PostDetailType = S['PostDetail']
export type PostPage = S['PostPage']
export type PostCreatePayload = S['PostCreate']
export type PostUpdatePayload = S['PostUpdate']
export type UploadTicket = S['UploadTicket']
export type UploadVerification = S['UploadVerification']
export type PostKind = Post['kind']
export type PostStatus = Post['status']
export type UploadStatus = Post['upload_status']
export type CategoryOption = S['CategoryOut']
export type LanguageOption = S['LanguageOut']

export type VoiceDraftResponse = S['VoiceDraftResponse']
export type VoiceDraftSuggestion = S['VoiceDraftSuggestion']

export type NotificationItem = S['NotificationRead']
export type NotificationPage = S['NotificationPage']
export type UnreadCount = S['UnreadCount']
export type AccountSummary = S['AccountSummary']

export type OrderStatus = Order['status']
export type ShipmentStatus = Shipment['status']
export type QuantityUnit = 'kg' | 'quintal'
export type CropGrade = 'A' | 'B' | 'C'

/** All eight account roles, in the order the backend documents them. */
export const ALL_ROLES: Role[] = [
  'farmer',
  'buyer',
  'retailer',
  'transporter',
  'warehouse_operator',
  'worker',
  'content_creator',
  'equipment_owner',
]

/** Roles that have a dashboard in this phase, with a friendly label. */
export const DASHBOARD_ROLES: { role: Role; label: string; path: string }[] = [
  { role: 'farmer', label: 'Farmer', path: '/farmer' },
  { role: 'buyer', label: 'Buyer', path: '/buyer' },
  { role: 'retailer', label: 'Retailer', path: '/buyer' },
  { role: 'transporter', label: 'Transporter', path: '/transporter' },
  { role: 'warehouse_operator', label: 'Warehouse', path: '/warehouse' },
  { role: 'worker', label: 'Worker', path: '/worker' },
  { role: 'equipment_owner', label: 'Equipment', path: '/equipment-owner' },
  { role: 'content_creator', label: 'Studio', path: '/creator' },
]

/** Roles that can publish jobs (Phase 5B). */
export const EMPLOYER_ROLES: Role[] = ['farmer', 'warehouse_operator']

/** Roles that can browse and book storage (Phase 5A). */
export const STORAGE_CUSTOMER_ROLES: Role[] = ['farmer', 'buyer', 'retailer']

export function dashboardsFor(roles: Role[]) {
  return DASHBOARD_ROLES.filter((d) => roles.includes(d.role))
}

// --- Phase 12: reporting and moderation ---
export type ReportReasonValue = S['ReportCreate']['reason']
export type ReportAcceptedType = S['ReportAccepted']
export type ReportReviewType = S['ReportReview']
export type ReportPageType = S['ReportPage']
export type ModerationStateType = S['ModerationState']

// --- Phase 13: farms and crop cycles ---
export type Farm = S['FarmRead']
export type FarmWithCyclesType = S['FarmWithCycles']
export type FarmWritePayload = S['FarmWrite']
export type FarmUpdatePayload = S['FarmUpdate']
export type CropCycle = S['CycleRead']
export type CycleWritePayload = S['CycleWrite']
export type CycleUpdatePayload = S['CycleUpdate']
export type AreaUnit = S['FarmWrite']['area_unit']
export type CropStatus = S['CycleWrite']['status']

// --- Phase 14: crop calendar and activities ---
export type Activity = S['ActivityRead']
export type ActivityPageType = S['ActivityPage']
export type ActivityType = S['ActivityCreate']['activity_type']
export type ActivityView = ActivityPageType['view']
export type ActivityCreatePayload = S['ActivityCreate']
export type ActivityCompletePayload = S['ActivityComplete']
export type TodayDashboardType = S['TodayDashboard']
export type PendingSale = S['PendingSale']

// --- Phase 15: harvest lots ---
export type HarvestLot = S['HarvestLotRead']
export type HarvestLotPageType = S['HarvestLotPage']
export type HarvestLotCreatePayload = S['HarvestLotCreate']
export type HarvestSummary = { available_kg: string }

// --- Phase 16: soil health records ---
export type SoilTest = S['SoilTestRead']
export type SoilTestPageType = S['SoilTestPage']
export type SoilTestCreatePayload = S['SoilTestCreate']
export type SoilReportTicket = S['SoilReportUploadTicket']
export type SoilReportLink = S['SoilReportRead']

// --- Phase 17: farm finance ---
export type FinanceEntry = S['FinanceEntryRead']
export type FinanceEntryWritePayload = S['FinanceEntryWrite']
export type FinancePageType = S['FinancePage']
export type FinanceTotalsType = S['FinanceTotals']
export type FinanceOverviewType = S['FinanceOverview']
export type FinanceKind = FinanceEntry['kind']
export type ConfirmedPaymentsPageType = S['ConfirmedPaymentsPage']
export type ConfirmedPaymentRowType = S['ConfirmedPaymentRow']

// --- Phase 19: buyer purchase requests ---
export type PurchaseRequest = S['RequestRead']

// --- Buyer Workspace reads ---
export type BuyerDashboard = S['BuyerDashboard']
export type ActivePurchase = S['ActivePurchaseRead']
export type PurchaseRow = S['PurchaseRow']
export type PurchasePageType = S['PurchasePage']
export type SpendSummary = S['SpendRead']
export type PublicFarmerProfile = S['PublicFarmerProfile']
export type MandiPrices = S['MandiPriceRead']
export type PurchaseRequestPage = S['RequestPage']
export type PurchaseRequestCreatePayload = S['RequestCreate']
export type PurchaseRequestUpdatePayload = S['RequestUpdate']

// --- Phase 20: farmer offers ---
export type Offer = S['OfferRead']
export type OfferPageType = S['OfferPage']
export type OfferCreatePayload = S['OfferCreate']
export type OfferStatusValue = Offer['status']
export type AcceptOfferResponse = S['OrderCreatedResponse']
export type CounterOffer = S['CounterRead']
export type CounterPageType = S['CounterPage']
export type CounterCreatePayload = S['CounterCreate']
export type CounterStatusValue = CounterOffer['status']
export type CounterRespondedResponse = S['CounterRespondedResponse']

// --- Sell My Crops: buyer offers on listings, farmer counters, and listing photos ---
export type ListingOffer = S['ListingOfferRead']
export type ListingOfferPageType = S['ListingOfferPage']
export type ListingOfferCreatePayload = S['ListingOfferCreate']
export type ListingOfferStatusValue = ListingOffer['status']
export type ListingOfferAcceptedResponse = S['ListingOfferAccepted']
export type ListingCounter = S['ListingCounterRead']
export type ListingCounterPageType = S['ListingCounterPage']
export type ListingCounterCreatePayload = S['ListingCounterCreate']
export type ListingCounterStatusValue = ListingCounter['status']
export type ListingCounterRespondedResponse = S['ListingCounterResponded']
export type ListingPhoto = S['ListingPhotoRead']
export type ListingPhotoUploadTicket = S['PhotoUploadTicket']
export type ListingPhotoAttachPayload = S['PhotoAttachRequest']
export type Shop = S['ShopRead']
export type ShopWithProducts = S['ShopWithProducts']
export type ShopWritePayload = S['ShopWrite']
export type Product = S['ProductRead']
export type ProductPageType = S['ProductPage']
export type ProductWritePayload = S['ProductWrite']
export type ShopOrder = S['ShopOrderRead']
export type ShopOrderPageType = S['ShopOrderPage']
export type ShopOrderCreatePayload = S['ShopOrderCreate']

// --- Retailer Workspace: batches, fulfilment, reports, customers, payments ---
export type ProductDetail = S['ProductDetail']
export type Batch = S['BatchRead']
export type BatchPageType = S['BatchPage']
export type BatchWritePayload = S['BatchWrite']
export type PriceRevision = S['PriceRevisionRead']
export type PriceRevisionPayload = S['PriceRevisionCreate']
export type DeclinePayload = S['DeclineCreate']
export type FulfilmentMethod = ShopOrder['fulfilment']
export type OrderAction = NonNullable<ShopOrder['allowed_actions']>[number]
export type ShopVerificationStatus = Shop['verification_status']
export type OpeningHours = NonNullable<Shop['opening_hours']>
export type RetailerDashboard = S['DashboardRead']
export type SalesReportType = S['SalesReport']
export type SalesBucket = S['SalesBucket']
export type ReportGranularity = SalesReportType['granularity']
export type Customer = S['CustomerSummary']
export type CustomerPageType = S['CustomerPage']
export type CustomerHistoryType = S['CustomerHistory']
export type RecordedPaymentType = S['RecordedPayment']
export type OrderPaymentsType = S['OrderPayments']
export type RecordPaymentPayload = S['PaymentRecordCreate']

// --- Government Schemes MVP ---
export type Scheme = S['SchemeRead']
export type SchemePageType = S['SchemePage']
export type SchemeCategoryValue = Scheme['category']
export type SchemeLevel = Scheme['level']
export type SchemeApplicationStatus = Scheme['application_status']
export type SchemeAction = Scheme['action']
export type SchemeCoverageType = S['SchemeCoverage']
export type SchemeCoverageOption = S['SchemeCoverageOption']
export type SavedScheme = S['SavedSchemeRead']
export type SavedSchemePage = S['SavedSchemePage']
export type SchemeWritePayload = S['SchemeWrite']
export type SchemePublishResult = S['SchemePublishResult']
export type StaffScheme = S['StaffSchemeRead']
export type StaffSchemePage = S['StaffSchemePage']
export type StaffRoles = S['StaffRolesRead']
