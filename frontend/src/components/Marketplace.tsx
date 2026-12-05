import { Card, SectionTitle } from './ui'

/**
 * **Farmer Marketplace** hub.
 *
 * One entry on the Farmer dashboard that collects the six things a farmer comes to
 * KRISHIMA to do. Each tile routes to the *existing* farmer-facing screen — this hub
 * adds navigation only; the work itself stays in the listing/order/shipment/payment
 * flows it links to. `Sell My Crops` opens the Sales group with its own four views
 * (Create listing, My listings, Incoming orders, Selling history).
 *
 * Every tile here has a real destination. If a destination ever goes missing, the
 * audit in the sprint report says so — a tile must never point at a dead screen.
 */

export type MarketplaceSection =
  | 'sell'
  | 'supplies'
  | 'equipment'
  | 'workers'
  | 'transport'
  | 'storage'

interface Tile {
  key: MarketplaceSection
  icon: string
  title: string
  description: string
  testId: string
}

const TILES: Tile[] = [
  {
    key: 'sell',
    icon: '🌾',
    title: 'Sell My Crops',
    description: 'Create listings, track incoming orders and your selling history.',
    testId: 'marketplace-sell',
  },
  {
    key: 'supplies',
    icon: '🛒',
    title: 'Farm Supplies',
    description: 'Buy seeds, fertiliser, tools and other farm inputs from shops.',
    testId: 'marketplace-supplies',
  },
  {
    key: 'equipment',
    icon: '🚜',
    title: 'Equipment Rental',
    description: 'Rent tractors and farm machines by the day.',
    testId: 'marketplace-equipment',
  },
  {
    key: 'workers',
    icon: '👷',
    title: 'Find Workers',
    description: 'See available farm workers and hire them for harvest work.',
    testId: 'marketplace-workers',
  },
  {
    key: 'transport',
    icon: '🚚',
    title: 'Transport Services',
    description: 'Assign a transporter to a confirmed sale and follow delivery.',
    testId: 'marketplace-transport',
  },
  {
    key: 'storage',
    icon: '🏭',
    title: 'Storage & Warehouse',
    description: 'Find warehouses, book storage and see your bookings.',
    testId: 'marketplace-storage',
  },
]

export function MarketplacePanel({ onOpen }: { onOpen: (section: MarketplaceSection) => void }) {
  return (
    <div data-testid="marketplace">
      <SectionTitle>Marketplace</SectionTitle>
      <p className="mb-3 text-sm text-stone-600">
        Everything you do with your harvest and your farm, in one place.
      </p>
      <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {TILES.map((tile) => (
          <li key={tile.key}>
            <button
              className="w-full text-left"
              onClick={() => onOpen(tile.key)}
              data-testid={tile.testId}
              data-section={tile.key}
            >
              <Card className="h-full transition hover:border-leaf-300">
                <div className="flex items-start gap-3">
                  <span aria-hidden className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-leaf-50 text-xl">
                    {tile.icon}
                  </span>
                  <div className="min-w-0">
                    <p className="text-base font-bold text-stone-900">{tile.title}</p>
                    <p className="mt-0.5 text-sm text-stone-600">{tile.description}</p>
                  </div>
                </div>
              </Card>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
