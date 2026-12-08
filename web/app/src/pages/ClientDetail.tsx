import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { api, errorMessage } from '../api/client'
import type { BatchOut, ClientOut, EnrollmentOut, InvoiceDocumentOut, InvoiceOut, NoteOut, Page, PricingOptionOut, ServiceOut, SubscriptionOut } from '../api/types'
import { NOTE_CHANNELS } from '../api/types'
import { age, fullDate, rupees } from '../lib/format'
import {
  Badge, Button, ErrorNote, Field, Modal, EmptyState, Panel, SealHeading, SelectField,
  Spinner, Table, TextArea, statusTone,
} from '../components/ui'
import { ClientForm } from './Clients'

const TABS = ['Details', 'Company & family', 'Notes', 'Invoices', 'Subscriptions', 'Enrollments'] as const
type Tab = (typeof TABS)[number]

function Item({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="eyebrow">{label}</div>
      <div className="mt-0.5 text-sm">{children ?? '—'}</div>
    </div>
  )
}

export default function ClientDetail() {
  const { id } = useParams()
  // Tab lives in the URL (?tab=Invoices) so returning to this client — e.g. from an
  // invoice's Back button — lands on the same tab, not the default Details.
  const [params, setParams] = useSearchParams()
  const rawTab = params.get('tab')
  const tab: Tab = (TABS as readonly string[]).includes(rawTab ?? '') ? (rawTab as Tab) : 'Details'
  const setTab = (t: Tab) => setParams({ tab: t })
  const [editing, setEditing] = useState(false)
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  const { data: client, isLoading } = useQuery({
    queryKey: ['client', id],
    queryFn: async () => (await api.get<ClientOut>(`/clients/${id}`)).data,
  })

  const archive = useMutation({
    mutationFn: async () => api.delete(`/clients/${id}`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['clients'] })
      navigate('/clients')
    },
  })

  if (isLoading || !client) return <Spinner />

  const flags = [
    client.do_not_contact && 'Do not contact',
    client.do_not_email && 'Do not email',
    client.do_not_call && 'Do not call',
  ].filter(Boolean) as string[]

  return (
    <div>
      <div className="flex items-start justify-between">
        <div>
          <SealHeading eyebrow="Client profile">{client.name}</SealHeading>
          <div className="-mt-3 mb-4 flex items-center gap-3">
            {client.name_hint && <span className="text-sm text-brown-mid">{client.name_hint}</span>}
            <Badge tone={statusTone(client.lifecycle_stage)}>{client.lifecycle_stage}</Badge>
            {flags.map((f) => (
              <span key={f} className="font-mono text-[11px] text-orange-deep">{f}</span>
            ))}
          </div>
        </div>
        <div className="flex gap-2">
          <Button onClick={() => setEditing(true)}>Edit details</Button>
          <Button
            intent="danger"
            onClick={() => {
              if (confirm(`Archive ${client.name}? The record is kept but hidden.`)) archive.mutate()
            }}
          >
            Archive
          </Button>
        </div>
      </div>

      <div className="mb-5 flex gap-1 border-b border-gold-soft">
        {TABS.map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`px-3 py-2 text-sm cursor-pointer border-b-2 -mb-px transition-colors ${
              tab === t ? 'border-orange font-semibold text-brown' : 'border-transparent text-brown-mid hover:text-brown'
            }`}
          >
            {t}
          </button>
        ))}
      </div>

      {tab === 'Details' && (
        <Panel className="grid grid-cols-2 gap-x-8 gap-y-4 p-5 lg:grid-cols-3">
          <Item label="Phone">{client.phone && <span className="font-mono">{client.phone}</span>}</Item>
          <Item label="Email">{client.email && <span className="font-mono">{client.email}</span>}</Item>
          <Item label="Gender">{client.gender}</Item>
          <Item label="Date of birth">
            {client.date_of_birth && `${fullDate(client.date_of_birth)} · ${age(client.date_of_birth)} yrs`}
          </Item>
          <Item label="Joining date">{client.joining_date && fullDate(client.joining_date)}</Item>
          <Item label="Lead source">{client.lead_source}</Item>
          <Item label="Work">{client.work}</Item>
          <Item label="GSTIN">{client.gstin && <span className="font-mono">{client.gstin}</span>}</Item>
          <Item label="Address">{client.address}</Item>
          <Item label="Description">{client.description}</Item>
          <Item label="Created">{fullDate(client.created_at.slice(0, 10))}</Item>
        </Panel>
      )}

      {tab === 'Company & family' && (
        <Panel className="p-5 space-y-5">
          <div className="grid grid-cols-2 gap-4">
            <Item label="Company">{client.company_name}</Item>
            <Item label="Company contact">{client.company_contact}</Item>
          </div>
          <div className="grid grid-cols-2 gap-4">
            <Item label="Family link">
              {client.family_link_id ? (
                <Link to={`/clients/${client.family_link_id}`} className="text-orange-deep hover:text-orange">
                  {client.family_link_name}
                </Link>
              ) : (
                '—'
              )}
            </Item>
            <Item label="Linked by">
              {client.linked_by.length
                ? client.linked_by.map((r, i) => (
                    <span key={r.id}>
                      {i > 0 && ' · '}
                      <Link to={`/clients/${r.id}`} className="text-orange-deep hover:text-orange">{r.name}</Link>
                    </span>
                  ))
                : '—'}
            </Item>
          </div>
          <p className="text-xs text-brown-mid">
            Set the company details and family link from “Edit details”.
          </p>
        </Panel>
      )}

      {tab === 'Notes' && <NotesTab clientId={client.id} />}
      {tab === 'Invoices' && <InvoicesTab clientId={client.id} />}
      {tab === 'Subscriptions' && (
        <SubscriptionsTab clientId={client.id} />
      )}
      {tab === 'Enrollments' && <EnrollmentsTab clientId={client.id} />}

      {editing && (
        <ClientForm
          initial={client}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false)
            queryClient.invalidateQueries({ queryKey: ['client', id] })
          }}
        />
      )}
    </div>
  )
}

// ---------------------------------------------------------------- notes

function NotesTab({ clientId }: { clientId: string }) {
  const queryClient = useQueryClient()
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10))
  const [channel, setChannel] = useState<string>('Call')
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)

  const { data: notes } = useQuery({
    queryKey: ['notes', clientId],
    queryFn: async () => (await api.get<NoteOut[]>(`/clients/${clientId}/notes`)).data,
  })

  const add = useMutation({
    mutationFn: async () => api.post(`/clients/${clientId}/notes`, { date, channel, text }),
    onSuccess: () => {
      setText('')
      setError(null)
      queryClient.invalidateQueries({ queryKey: ['notes', clientId] })
    },
    onError: (e) => setError(errorMessage(e)),
  })

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_320px]">
      <div className="space-y-3">
        {!notes?.length && (
          <Panel><EmptyState title="No contact notes yet" hint="Notes are append-only — newest first." /></Panel>
        )}
        {notes?.map((n) => (
          <Panel key={n.id} className="p-4">
            <div className="flex items-center gap-3 font-mono text-[11px] text-brown-mid">
              <span>{fullDate(n.date)}</span>
              <Badge>{n.channel}</Badge>
              <span>by {n.author_name}</span>
            </div>
            <p className="mt-2 text-sm whitespace-pre-wrap">{n.text}</p>
          </Panel>
        ))}
      </div>
      <Panel className="h-fit p-4">
        <h3 className="font-display font-bold mb-3">Add note</h3>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            add.mutate()
          }}
          className="space-y-3"
        >
          <Field label="Date" type="date" value={date} onChange={(e) => setDate(e.target.value)} required />
          <SelectField label="Channel" value={channel} onChange={(e) => setChannel(e.target.value)}>
            {NOTE_CHANNELS.map((c) => <option key={c}>{c}</option>)}
          </SelectField>
          <TextArea label="Note" value={text} onChange={(e) => setText(e.target.value)} required />
          <ErrorNote message={error} />
          <Button intent="accent" type="submit" disabled={add.isPending} className="w-full">
            Append note
          </Button>
        </form>
      </Panel>
    </div>
  )
}

// ---------------------------------------------------------------- invoices

function InvoicesTab({ clientId }: { clientId: string }) {
  const queryClient = useQueryClient()
  const [message, setMessage] = useState<string | null>(null)
  const [advancing, setAdvancing] = useState(false)
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['client-invoices', clientId] })

  const { data: invoices } = useQuery({
    queryKey: ['client-invoices', clientId],
    queryFn: async () => (await api.get<InvoiceOut[]>(`/clients/${clientId}/invoices`)).data,
  })

  const generate = useMutation({
    mutationFn: async () =>
      (await api.post<{ created: number }>('/invoices/generate-missing', { client_id: clientId })).data,
    onSuccess: (d) => {
      setMessage(`${d.created} invoice(s) created`)
      refresh()
    },
    onError: (e) => setMessage(errorMessage(e)),
  })

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <span className="font-mono text-xs text-brown-mid">{message}</span>
        <div className="flex gap-2">
          <Button onClick={() => setAdvancing(true)}>Bill in advance</Button>
          <Button intent="accent" onClick={() => generate.mutate()} disabled={generate.isPending}>
            Generate missing invoices
          </Button>
        </div>
      </div>
      {advancing && (
        <AdvanceBillModal
          clientId={clientId}
          onClose={() => setAdvancing(false)}
          onDone={(created) => {
            setAdvancing(false)
            setMessage(`${created} advance invoice(s) created`)
            refresh()
          }}
        />
      )}
      {!invoices?.length ? (
        <Panel><EmptyState title="No invoices" hint="Invoices are generated from active subscriptions." /></Panel>
      ) : (
        <InvoiceTable invoices={invoices} onChanged={refresh} />
      )}
    </div>
  )
}

function AdvanceBillModal({
  clientId,
  onClose,
  onDone,
}: {
  clientId: string
  onClose: () => void
  onDone: (created: number) => void
}) {
  const [periods, setPeriods] = useState('1')
  const [error, setError] = useState<string | null>(null)

  const save = useMutation({
    mutationFn: async () =>
      (
        await api.post<{ created: number }>(`/clients/${clientId}/invoices/advance`, {
          periods: Number(periods),
        })
      ).data,
    onSuccess: (d) => onDone(d.created),
    onError: (e) => setError(errorMessage(e)),
  })

  return (
    <Modal title="Bill in advance" onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); save.mutate() }} className="space-y-4">
        <p className="text-sm text-muted">
          Generate the next upcoming invoice(s) for this client's active subscriptions,
          ahead of the automatic schedule — useful when they want to pay early.
        </p>
        <Field
          label="Upcoming periods to bill"
          type="number"
          min={1}
          max={24}
          required
          value={periods}
          onChange={(e) => setPeriods(e.target.value)}
          hint="One per subscription per period (e.g. next 2 months)"
        />
        <ErrorNote message={error} />
        <div className="flex justify-end gap-3">
          <Button type="button" onClick={onClose}>Cancel</Button>
          <Button intent="accent" type="submit" disabled={save.isPending || !periods}>
            Generate
          </Button>
        </div>
      </form>
    </Modal>
  )
}

export function InvoiceTable({ invoices, onChanged }: { invoices: InvoiceOut[]; onChanged: () => void }) {
  const loc = useLocation()
  // Where this table is being viewed from — so the invoice's Back button returns here
  // (e.g. the client's Invoices tab), not the global invoices list.
  const from = loc.pathname + loc.search
  const [paying, setPaying] = useState<InvoiceOut | null>(null)
  const mark = useMutation({
    mutationFn: async ({ id, status }: { id: string; status: 'paid' | 'void' }) =>
      api.patch(`/invoices/${id}`, { status }),
    onSuccess: onChanged,
  })
  // Only a voided invoice is safe to delete — it bills nothing and generation ignores
  // it. The server enforces the same rule.
  const del = useMutation({
    mutationFn: async (id: string) => api.delete(`/invoices/${id}`),
    onSuccess: onChanged,
  })
  // Selection for bulk download. Only ids still on screen count, so a filter change
  // can't leave invisible invoices in the download.
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const selected = invoices.filter((i) => picked.has(i.id))
  const allPicked = invoices.length > 0 && selected.length === invoices.length
  // The last checkbox clicked — the far end of a shift-click range.
  const [anchor, setAnchor] = useState<string | null>(null)
  // Shift-click sets every row between the anchor and this one to the state this
  // click gives the clicked row, so it can select or deselect a run.
  const toggle = (id: string, shift: boolean) => {
    const turnOn = !picked.has(id)
    const from = anchor ? invoices.findIndex((i) => i.id === anchor) : -1
    const to = invoices.findIndex((i) => i.id === id)
    const ids =
      shift && from !== -1
        ? invoices.slice(Math.min(from, to), Math.max(from, to) + 1).map((i) => i.id)
        : [id]
    setPicked((prev) => {
      const next = new Set(prev)
      for (const x of ids) {
        if (turnOn) next.add(x)
        else next.delete(x)
      }
      return next
    })
    setAnchor(id)
  }
  const [busy, setBusy] = useState<string | null>(null) // invoice id, or 'bulk'
  const [progress, setProgress] = useState<string | null>(null)
  const [dlError, setDlError] = useState<string | null>(null)

  const fetchDocument = async (id: string) =>
    (await api.get<InvoiceDocumentOut>(`/invoices/${id}`)).data

  async function downloadOne(id: string) {
    setBusy(id)
    setDlError(null)
    try {
      const { downloadInvoicePdf } = await import('../lib/invoicePdf')
      await downloadInvoicePdf(await fetchDocument(id))
    } catch (e) {
      setDlError(errorMessage(e))
    } finally {
      setBusy(null)
    }
  }

  async function downloadSelected() {
    setBusy('bulk')
    setDlError(null)
    try {
      const ids = selected.map((i) => i.id)
      if (ids.length === 1) {
        await downloadOne(ids[0])
        return
      }
      setProgress(`Fetching ${ids.length} invoices…`)
      // A few requests at a time — enough to be quick without flooding the API.
      const docs: InvoiceDocumentOut[] = new Array(ids.length)
      let next = 0
      await Promise.all(
        Array.from({ length: Math.min(4, ids.length) }, async () => {
          while (next < ids.length) {
            const k = next++
            docs[k] = await fetchDocument(ids[k])
          }
        }),
      )
      const { downloadInvoicesZip } = await import('../lib/invoicePdf')
      await downloadInvoicesZip(docs, (done) => setProgress(`Preparing PDF ${done} of ${docs.length}…`))
      setPicked(new Set())
    } catch (e) {
      setDlError(errorMessage(e))
    } finally {
      setBusy(null)
      setProgress(null)
    }
  }

  return (
    <>
      <div className="mb-2 flex min-h-9 items-center gap-3">
        {selected.length > 0 ? (
          <>
            <span className="text-sm text-brown">{selected.length} selected</span>
            <Button className="!px-2 !py-1 text-xs" onClick={downloadSelected} disabled={busy !== null}>
              {busy === 'bulk'
                ? 'Preparing…'
                : selected.length === 1 ? 'Download PDF' : `Download ${selected.length} as ZIP`}
            </Button>
            <button
              type="button"
              className="text-xs text-brown-mid underline cursor-pointer"
              onClick={() => setPicked(new Set())}
              disabled={busy !== null}
            >
              Clear selection
            </button>
            {progress && <span className="font-mono text-xs text-brown-mid">{progress}</span>}
          </>
        ) : (
          <span className="text-xs text-muted">
            Tick invoices to download several at once — shift-click to tick a range.
          </span>
        )}
      </div>
      <ErrorNote message={dlError} />
      <Table
        head={[
          <input
            key="all"
            type="checkbox"
            aria-label="Select all invoices"
            checked={allPicked}
            onChange={() => setPicked(allPicked ? new Set() : new Set(invoices.map((i) => i.id)))}
            className="cursor-pointer"
          />,
          'Number', 'Client', 'Service', 'Period', 'Covers', 'Amount', 'Status', 'Paid on', '',
        ]}
      >
        {invoices.map((inv) => (
          <tr key={inv.id} className={picked.has(inv.id) ? 'bg-yellow-pale/40' : undefined}>
            <td className="px-4 py-2.5">
              <input
                type="checkbox"
                aria-label={`Select ${inv.number}`}
                checked={picked.has(inv.id)}
                // React fires a checkbox's onChange from its click, so shiftKey is there.
                onChange={(e) => toggle(inv.id, (e.nativeEvent as MouseEvent).shiftKey)}
                className="cursor-pointer"
              />
            </td>
            <td className="px-4 py-2.5 font-mono text-xs">
              <Link to={`/invoices/${inv.id}`} state={{ from }} className="text-orange-deep hover:text-orange">
                {inv.number}
              </Link>
            </td>
            <td className="px-4 py-2.5">
              <Link to={`/clients/${inv.client_id}`} className="text-orange-deep hover:text-orange">{inv.client_name}</Link>
              {inv.client_name_hint && <div className="text-xs text-brown-mid">{inv.client_name_hint}</div>}
            </td>
            <td className="px-4 py-2.5 text-xs">{inv.service_name ?? inv.description}</td>
            <td className="px-4 py-2.5 font-mono text-xs">{inv.period_label}</td>
            <td className="px-4 py-2.5 font-mono text-xs whitespace-nowrap">
              {inv.subscription_id ? (
                <>
                  {fullDate(inv.period_start)} – {fullDate(inv.period_end)}
                  {inv.period_end_adjusted && (
                    <span className="ml-1 text-[10px] uppercase tracking-wide text-muted">adjusted</span>
                  )}
                </>
              ) : (
                '—'
              )}
            </td>
            <td className="px-4 py-2.5 font-mono text-xs">
              {rupees(inv.amount)}
              {Math.abs(Number(inv.carried_in)) >= 0.005 && (
                <div className="text-[11px] text-brown-mid">
                  {Number(inv.carried_in) > 0 ? 'incl.' : 'after'}{' '}
                  {rupees(String(Math.abs(Number(inv.carried_in))))}{' '}
                  {Number(inv.carried_in) > 0 ? 'brought forward' : 'credit'}
                </div>
              )}
              {/* Only surface the paid amount when a difference was carried forward —
                  it still affects a future invoice. Full payments and settled
                  differences are closed, so they add nothing here. */}
              {inv.status === 'paid' && inv.difference_carried && inv.paid_amount != null && (
                <div className="text-[11px] text-orange-deep">
                  paid {rupees(inv.paid_amount)} ·{' '}
                  {rupees(String(Math.abs(Number(inv.amount) - Number(inv.paid_amount))))}{' '}
                  {Number(inv.paid_amount) < Number(inv.amount) ? 'carried' : 'credited'}
                </div>
              )}
            </td>
            <td className="px-4 py-2.5">
              <Badge tone={inv.status === 'paid' ? 'active' : inv.overdue ? 'pending' : 'draft'}>
                {inv.overdue ? 'Overdue' : inv.status === 'due' ? 'Due' : inv.status === 'paid' ? 'Paid' : 'Void'}
              </Badge>
            </td>
            <td className="px-4 py-2.5 font-mono text-xs whitespace-nowrap">
              {inv.status !== 'paid'
                ? '—'
                : inv.payment_date
                  ? fullDate(inv.payment_date)
                  : <span className="font-sans text-brown-mid">Not recorded</span>}
            </td>
            <td className="px-4 py-2.5 text-right whitespace-nowrap">
              <Button
                className="!px-2 !py-1 text-xs"
                onClick={() => downloadOne(inv.id)}
                disabled={busy !== null}
              >
                {busy === inv.id ? 'Preparing…' : 'Download'}
              </Button>{' '}
              {inv.status === 'due' && (
                <>
                  <Button className="!px-2 !py-1 text-xs" onClick={() => setPaying(inv)}>
                    Mark paid
                  </Button>{' '}
                  <Button intent="danger" className="!px-2 !py-1 text-xs" onClick={() => mark.mutate({ id: inv.id, status: 'void' })}>
                    Void
                  </Button>
                </>
              )}
              {inv.status === 'void' && (
                <Button
                  intent="danger"
                  className="!px-2 !py-1 text-xs"
                  onClick={() => {
                    if (confirm(`Delete ${inv.number} permanently? This voided invoice will be removed for good.`))
                      del.mutate(inv.id)
                  }}
                >
                  Delete
                </Button>
              )}
            </td>
          </tr>
        ))}
      </Table>
      {paying && (
        <PaymentModal
          invoice={paying}
          onClose={() => setPaying(null)}
          onSaved={() => { setPaying(null); onChanged() }}
        />
      )}
    </>
  )
}

// Editing a subscription invoice means moving its period end — its amount comes from
// the billing engine. Opened from the invoice view's Edit button.
export function AdjustPeriodModal({
  invoice,
  onClose,
  onSaved,
}: {
  invoice: InvoiceOut
  onClose: () => void
  onSaved: () => void
}) {
  const [periodEnd, setPeriodEnd] = useState(invoice.period_end)
  const [error, setError] = useState<string | null>(null)
  // Set when the server reports an overlap the form didn't foresee (stale list).
  const [serverOverlap, setServerOverlap] = useState(false)

  const dayDiff = (a: string, b: string) =>
    Math.round((new Date(a).getTime() - new Date(b).getTime()) / 86400000) || 0

  // An earlier period (an admin correction) is followed by an issued invoice, which
  // keeps its dates — so the new end may run into it.
  const next = invoice.next_period_start
  const overlapDays = next && periodEnd >= next ? dayDiff(periodEnd, next) + 1 : 0
  const gapDays = next && periodEnd < next ? dayDiff(next, periodEnd) - 1 : 0
  const confirmOverlap = overlapDays > 0 || serverOverlap

  const save = useMutation({
    mutationFn: async () =>
      api.patch(`/invoices/${invoice.id}`, {
        period_end: periodEnd,
        ...(confirmOverlap && { allow_overlap: true }),
      }),
    onSuccess: onSaved,
    onError: (e) => {
      if (isAxiosError(e) && e.response?.status === 409) setServerOverlap(true)
      setError(errorMessage(e))
    },
  })

  const days = dayDiff(periodEnd, invoice.period_end)

  return (
    <Modal title={`Edit invoice · ${invoice.number}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); save.mutate() }} className="space-y-4">
        <p className="text-sm text-muted">
          Currently covers{' '}
          <span className="font-mono">{fullDate(invoice.period_start)} – {fullDate(invoice.period_end)}</span>.{' '}
          {next ? (
            <>
              This is a correction to an earlier period:{' '}
              <span className="font-mono">{invoice.next_invoice_number}</span> and later
              invoices keep their dates.
            </>
          ) : (
            <>
              Move the end out to extend it, or in to close early once everything is
              delivered. Every later period shifts with it.
            </>
          )}{' '}
          The amount stays <span className="font-mono">{rupees(invoice.amount)}</span>
          {invoice.status === 'paid' && ' and the invoice stays paid'}.
        </p>
        <Field
          label="Period ends"
          type="date"
          required
          min={invoice.period_start}
          value={periodEnd}
          onChange={(e) => setPeriodEnd(e.target.value)}
        />
        {days !== 0 && !next && (
          <p className="text-sm">
            {days > 0
              ? `Adds ${days} day${days === 1 ? '' : 's'}.`
              : `Closes ${-days} day${days === -1 ? '' : 's'} early.`}{' '}
            Next period starts{' '}
            <span className="font-mono">
              {fullDate(new Date(new Date(periodEnd).getTime() + 86400000).toISOString().slice(0, 10))}
            </span>.
          </p>
        )}
        {overlapDays > 0 && (
          <div className="rounded-[4px] border border-gold bg-yellow-pale px-3 py-2 text-sm text-brown">
            <strong>Overlap:</strong> this period would run{' '}
            {overlapDays} day{overlapDays === 1 ? '' : 's'} into{' '}
            <span className="font-mono">{invoice.next_invoice_number}</span>, which starts{' '}
            <span className="font-mono">{fullDate(next!)}</span>. Those days would be billed
            on both invoices. You can still save the change.
          </div>
        )}
        {days !== 0 && gapDays > 0 && (
          <p className="text-sm text-muted">
            Leaves {gapDays} day{gapDays === 1 ? '' : 's'} before{' '}
            <span className="font-mono">{invoice.next_invoice_number}</span> not covered by
            any invoice.
          </p>
        )}
        {/* A 409 here is the overlap notice when the list was stale; the button below
            then confirms it, so don't show it as a failure. */}
        <ErrorNote message={serverOverlap && overlapDays > 0 ? null : error} />
        <div className="flex justify-end gap-3">
          <Button type="button" onClick={onClose}>Cancel</Button>
          <Button intent="accent" type="submit" disabled={save.isPending || periodEnd === invoice.period_end}>
            {confirmOverlap ? 'Save with overlap' : 'Save period'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

// Records a payment on a due invoice, or — opened on a paid one from the invoice view —
// lets an admin correct a mis-keyed entry (PUT /invoices/:id/payment).
export function PaymentModal({
  invoice,
  onClose,
  onSaved,
}: {
  invoice: InvoiceOut
  onClose: () => void
  onSaved: () => void
}) {
  const correcting = invoice.status === 'paid'
  const [amount, setAmount] = useState(
    correcting && invoice.paid_amount != null ? invoice.paid_amount : invoice.amount,
  )
  // 'settle' closes the invoice at what was paid; 'carry' rides the difference forward.
  const [handling, setHandling] = useState<'settle' | 'carry'>(
    correcting && invoice.difference_carried ? 'carry' : 'settle',
  )
  // A new payment defaults to today. A correction keeps what was recorded — and if
  // nothing was (paid before payment dates were captured), starts blank so the real
  // date is entered rather than today's slipping in.
  const [paymentDate, setPaymentDate] = useState(
    correcting ? (invoice.payment_date ?? '') : new Date().toISOString().slice(0, 10),
  )
  const [paymentMethod, setPaymentMethod] = useState<string>(
    (correcting && invoice.payment_method) || 'UPI',
  )
  const [error, setError] = useState<string | null>(null)

  // The client's other payments on the chosen date — usually a sign this one was
  // already recorded. Shown as a check, not a block: two payments in a day happen.
  const { data: clientInvoices } = useQuery({
    queryKey: ['client-invoices', invoice.client_id],
    queryFn: async () =>
      (await api.get<InvoiceOut[]>(`/clients/${invoice.client_id}/invoices`)).data,
    enabled: !!invoice.client_id,
  })
  const sameDay = (clientInvoices ?? []).filter(
    (i) => i.id !== invoice.id && i.status === 'paid' && i.payment_date === paymentDate,
  )

  const paid = Number(amount)
  const billed = Number(invoice.amount)
  const diff = billed - paid // + = short, − = over
  const mismatch = Number.isFinite(paid) && Math.abs(diff) >= 0.005

  const save = useMutation({
    mutationFn: async () => {
      const entry = {
        paid_amount: amount,
        payment_date: paymentDate,
        payment_method: paymentMethod,
        carry_forward: mismatch && handling === 'carry',
      }
      return correcting
        ? api.put(`/invoices/${invoice.id}/payment`, entry)
        : api.patch(`/invoices/${invoice.id}`, { status: 'paid', ...entry })
    },
    onSuccess: onSaved,
    onError: (e) => setError(errorMessage(e)),
  })

  return (
    <Modal title={`${correcting ? 'Edit payment' : 'Record payment'} · ${invoice.number}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); save.mutate() }} className="space-y-4">
        <p className="text-sm text-muted">
          Billed <span className="font-mono">{rupees(invoice.amount)}</span>.{' '}
          {correcting
            ? 'Correct the payment as it was actually received.'
            : 'Enter what was actually received.'}
        </p>
        {correcting && invoice.difference_carried && invoice.paid_amount != null && (
          <p className="text-sm">
            The original entry carried{' '}
            <span className="font-mono">
              {rupees(String(Math.abs(Number(invoice.amount) - Number(invoice.paid_amount))))}
            </span>{' '}
            to this subscription&apos;s next invoice. Saving reverses that first. If a later
            invoice already includes it, the correction is applied to the next invoice
            generated.
          </p>
        )}
        <Field
          label="Amount received (₹)"
          type="number"
          min={0}
          step="0.01"
          required
          value={amount}
          onChange={(e) => setAmount(e.target.value)}
        />
        <div className="grid grid-cols-2 gap-4">
          <Field
            label="Payment date"
            type="date"
            required
            value={paymentDate}
            onChange={(e) => setPaymentDate(e.target.value)}
          />
          <SelectField
            label="Payment mode"
            value={paymentMethod}
            onChange={(e) => setPaymentMethod(e.target.value)}
          >
            {['UPI', 'Cash', 'Bank Transfer', 'Card', 'Cheque', 'Other'].map((m) => (
              <option key={m}>{m}</option>
            ))}
          </SelectField>
        </div>

        {sameDay.length > 0 && (
          <div className="rounded-[4px] border border-gold bg-yellow-pale px-3 py-2 text-sm text-brown">
            <strong>Already recorded on {fullDate(paymentDate)}:</strong>
            <ul className="mt-1 space-y-0.5">
              {sameDay.map((i) => (
                <li key={i.id} className="font-mono text-xs">
                  {i.number} · {rupees(i.paid_amount ?? i.amount)}
                  {i.payment_method ? ` · ${i.payment_method}` : ''}
                </li>
              ))}
            </ul>
            <p className="mt-1">Check this isn&apos;t the same payment before saving.</p>
          </div>
        )}

        {mismatch && (
          <div className="space-y-2 rounded-md bg-yellow-card p-3">
            <p className="text-sm">
              {diff > 0
                ? `Short by ${rupees(String(diff))}.`
                : `Over by ${rupees(String(-diff))}.`}{' '}
              What should happen to the difference?
            </p>
            <label className="flex items-start gap-2 text-sm">
              <input type="radio" className="mt-1 accent-orange" checked={handling === 'settle'}
                onChange={() => setHandling('settle')} />
              <span>
                <span className="font-semibold">Settle</span> — close this invoice at{' '}
                {rupees(amount)}. {diff > 0 ? 'The shortfall is written off.' : 'The extra is kept, no credit.'}
              </span>
            </label>
            <label className={`flex items-start gap-2 text-sm ${invoice.can_carry_forward ? '' : 'opacity-50'}`}>
              <input type="radio" className="mt-1 accent-orange" checked={handling === 'carry'}
                disabled={!invoice.can_carry_forward}
                onChange={() => setHandling('carry')} />
              <span>
                <span className="font-semibold">Carry forward</span> —{' '}
                {diff > 0
                  ? `add ${rupees(String(diff))} to this subscription's next invoice.`
                  : `credit ${rupees(String(-diff))} against the next invoice.`}
                {!invoice.can_carry_forward && ' (subscription has ended — no next invoice)'}
              </span>
            </label>
          </div>
        )}

        <ErrorNote message={error} />
        <div className="flex justify-end gap-3">
          <Button type="button" onClick={onClose}>Cancel</Button>
          <Button intent="accent" type="submit" disabled={save.isPending || !Number.isFinite(paid)}>
            {correcting ? 'Save payment' : mismatch ? 'Record payment' : 'Mark paid'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

// ---------------------------------------------------------------- subscriptions

const clampPct = (n: number) => Math.min(100, Math.max(0, n))
const round2 = (n: number) => Math.round(n * 100) / 100

// Pause (open-ended, until resumed) or resume a subscription (§3.7).
function HoldModal({
  sub,
  action,
  onClose,
  onDone,
}: {
  sub: SubscriptionOut
  action: 'pause' | 'resume'
  onClose: () => void
  onDone: (message: string) => void
}) {
  const today = new Date().toISOString().slice(0, 10)
  const [day, setDay] = useState(today)
  const [error, setError] = useState<string | null>(null)
  const pausing = action === 'pause'

  const save = useMutation({
    mutationFn: async () =>
      (
        await api.post<SubscriptionOut>(
          `/subscriptions/${sub.id}/${action}`,
          pausing ? { paused_on: day } : { resumed_on: day },
        )
      ).data,
    onSuccess: (out) => {
      const voided = out.voided_invoices ?? []
      onDone(
        pausing
          ? `${sub.service_name} paused from ${fullDate(day)}.` +
              (voided.length ? ` Voided ${voided.join(', ')}, which billed paused time.` : '')
          : `${sub.service_name} resumed on ${fullDate(day)}.`,
      )
    },
    onError: (e) => setError(errorMessage(e)),
  })

  return (
    <Modal title={`${pausing ? 'Pause' : 'Resume'} · ${sub.service_name}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); save.mutate() }} className="space-y-4">
        {pausing ? (
          <ul className="list-disc space-y-1 pl-5 text-sm text-muted">
            <li>No new bills are generated until it is resumed.</li>
            <li>Bills still due for periods starting on or after this date are voided. Paid bills are untouched.</li>
            <li>The client keeps their batch seat, marked as paused.</li>
          </ul>
        ) : (
          <p className="text-sm text-muted">
            Paused since <span className="font-mono">{sub.paused_on ? fullDate(sub.paused_on) : '—'}</span>.
            Billing restarts from this date — the next bill&apos;s period begins that day. If it
            falls inside a period already billed, billing continues from the next period.
          </p>
        )}
        <Field
          label={pausing ? 'Paused from' : 'Resume on'}
          type="date"
          required
          min={pausing ? sub.start_date : (sub.paused_on ?? undefined)}
          max={pausing ? today : undefined}
          value={day}
          onChange={(e) => setDay(e.target.value)}
        />
        <ErrorNote message={error} />
        <div className="flex justify-end gap-3">
          <Button type="button" onClick={onClose}>Cancel</Button>
          <Button intent="accent" type="submit" disabled={save.isPending || !day}>
            {pausing ? 'Pause subscription' : 'Resume subscription'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

function SubscriptionsTab({ clientId }: { clientId: string }) {
  const queryClient = useQueryClient()
  // null = closed; 'new' = create; a subscription = edit that one.
  const [editing, setEditing] = useState<SubscriptionOut | 'new' | null>(null)
  const [serviceId, setServiceId] = useState('')
  const [startDate, setStartDate] = useState(new Date().toISOString().slice(0, 10))
  const [discount, setDiscount] = useState('0')
  // Amount the client pays after the discount. Two-way bound with `discount`: editing the
  // percentage derives this, editing this derives the percentage.
  const [amount, setAmount] = useState('')
  const [pricingOptionId, setPricingOptionId] = useState('')
  const [error, setError] = useState<string | null>(null)
  const isOpen = editing !== null
  const editSub = editing && editing !== 'new' ? editing : null

  // effective = rate × (100 − pct) / 100, rounded to the rupee — matches the backend.
  const effFromPct = (rate: number, pct: number) => Math.round((rate * (100 - clampPct(pct))) / 100)

  const openNew = () => {
    setServiceId('')
    setStartDate(new Date().toISOString().slice(0, 10))
    setDiscount('0')
    setAmount('')
    setPricingOptionId('')
    setError(null)
    setEditing('new')
  }
  const openEdit = (s: SubscriptionOut) => {
    setServiceId(s.service_id)
    setStartDate(s.start_date)
    setDiscount(String(parseFloat(s.discount_pct)))
    const r = parseFloat(s.rate) || 0
    setAmount(r ? String(effFromPct(r, parseFloat(s.discount_pct) || 0)) : '')
    setPricingOptionId(s.pricing_option_id ?? '')
    setError(null)
    setEditing(s)
  }

  const { data: subs } = useQuery({
    queryKey: ['client-subs', clientId],
    queryFn: async () => (await api.get<SubscriptionOut[]>(`/clients/${clientId}/subscriptions`)).data,
  })
  const { data: services } = useQuery({
    queryKey: ['services', '', ''],
    queryFn: async () => (await api.get<Page<ServiceOut>>('/services', { params: { limit: 200 } })).data,
    enabled: isOpen,
  })

  const { data: catalog } = useQuery({
    queryKey: ['pricing-options'],
    queryFn: async () => (await api.get<PricingOptionOut[]>('/pricing-options')).data,
    enabled: isOpen,
  })

  const service = services?.items.find((s) => s.id === serviceId)
  // Every option the service prices is offered — the operator picks; no account-type gate.
  const eligible = service?.pricing_options ?? []
  const chosen = eligible.find((p) => p.pricing_option_id === pricingOptionId)

  // The base rate drives the discount ↔ amount conversion. On edit it is known from the
  // subscription row before the services list has loaded.
  const rateNum = parseFloat(service?.rate ?? editSub?.rate ?? '0') || 0
  const discountEffective = rateNum ? effFromPct(rateNum, parseFloat(discount) || 0) : 0

  const onDiscountChange = (v: string) => {
    setDiscount(v)
    setAmount(rateNum ? String(effFromPct(rateNum, parseFloat(v) || 0)) : '')
  }
  const onAmountChange = (v: string) => {
    setAmount(v)
    if (rateNum > 0) {
      const paid = parseFloat(v) || 0
      setDiscount(String(round2(clampPct(((rateNum - paid) / rateNum) * 100))))
    }
  }
  // When the base rate first becomes known (service picked on a new subscription, or the
  // services list loading) re-derive the amount from the current discount.
  useEffect(() => {
    if (pricingOptionId) return
    setAmount(rateNum ? String(effFromPct(rateNum, parseFloat(discount) || 0)) : '')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rateNum])

  const save = useMutation({
    mutationFn: async () => {
      const payload = {
        service_id: serviceId,
        start_date: startDate,
        pricing_option_id: pricingOptionId || null,
        discount_pct: pricingOptionId ? '0' : discount || '0',
      }
      return editSub
        ? api.put(`/subscriptions/${editSub.id}`, payload)
        : api.post(`/clients/${clientId}/subscriptions`, payload)
    },
    onSuccess: () => {
      setEditing(null)
      setError(null)
      queryClient.invalidateQueries({ queryKey: ['client-subs', clientId] })
      queryClient.invalidateQueries({ queryKey: ['client', clientId] })
    },
    onError: (e) => setError(errorMessage(e)),
  })

  // Shown after ending a subscription took the client out of a batch that required it.
  const [notice, setNotice] = useState<string | null>(null)
  const [holding, setHolding] = useState<{ sub: SubscriptionOut; action: 'pause' | 'resume' } | null>(null)
  const end = useMutation({
    mutationFn: async (id: string) =>
      (await api.patch<SubscriptionOut>(`/subscriptions/${id}`, { status: 'ended' })).data,
    onSuccess: (sub) => {
      const batches = sub.removed_from_batches ?? []
      setNotice(
        batches.length
          ? `Subscription ended. Also removed from ${batches.join(', ')}, which needed it.`
          : 'Subscription ended.',
      )
      queryClient.invalidateQueries({ queryKey: ['client-subs', clientId] })
      queryClient.invalidateQueries({ queryKey: ['client-enrollments', clientId] })
      queryClient.invalidateQueries({ queryKey: ['batches'] })
      queryClient.invalidateQueries({ queryKey: ['batch'] })
    },
    onError: (e) => setNotice(errorMessage(e)),
  })

  return (
    <div>
      {notice && <p className="mb-3 text-sm text-brown">{notice}</p>}
      <div className="mb-3 flex justify-end">
        <Button intent="accent" onClick={openNew}>New subscription</Button>
      </div>
      {!subs?.length ? (
        <Panel><EmptyState title="No subscriptions" hint="Subscribing a client promotes them to Customer." /></Panel>
      ) : (
        <Table head={['Service', 'Interval', 'Start', 'Rate', 'Pricing', 'Effective', 'Status', '']}>
          {subs.map((s) => (
            <tr key={s.id}>
              <td className="px-4 py-2.5">{s.service_name}</td>
              <td className="px-4 py-2.5 text-xs">{s.billing_interval}</td>
              <td className="px-4 py-2.5 font-mono text-xs">{fullDate(s.start_date)}</td>
              <td className="px-4 py-2.5 font-mono text-xs">{rupees(s.rate)}</td>
              <td className="px-4 py-2.5 text-xs">
                {s.pricing_option_name ?? `${parseFloat(s.discount_pct)}% discount`}
              </td>
              <td className="px-4 py-2.5 font-mono text-xs">{rupees(s.effective_rate)}</td>
              <td className="px-4 py-2.5">
                <Badge tone={s.status === 'active' ? 'active' : s.status === 'paused' ? 'pending' : 'draft'}>
                  {s.status === 'active' ? 'Active' : s.status === 'paused' ? 'Paused' : 'Ended'}
                </Badge>
                {s.status === 'paused' && s.paused_on && (
                  <div className="mt-0.5 font-mono text-[11px] text-brown-mid">since {fullDate(s.paused_on)}</div>
                )}
              </td>
              <td className="px-4 py-2.5 text-right whitespace-nowrap">
                {s.status === 'active' && (
                  <>
                    <Button className="!px-2 !py-1 text-xs" onClick={() => openEdit(s)}>Edit</Button>{' '}
                    <Button className="!px-2 !py-1 text-xs" onClick={() => setHolding({ sub: s, action: 'pause' })}>
                      Pause
                    </Button>{' '}
                    <Button
                      className="!px-2 !py-1 text-xs"
                      onClick={() => {
                        if (
                          confirm(
                            `End ${s.service_name}? If a batch this client is in requires it, they will be removed from that batch too.`,
                          )
                        )
                          end.mutate(s.id)
                      }}
                    >
                      End
                    </Button>
                  </>
                )}
                {s.status === 'paused' && (
                  <>
                    <Button className="!px-2 !py-1 text-xs" onClick={() => setHolding({ sub: s, action: 'resume' })}>
                      Resume
                    </Button>{' '}
                    <Button
                      className="!px-2 !py-1 text-xs"
                      onClick={() => {
                        if (
                          confirm(
                            `End ${s.service_name}? If a batch this client is in requires it, they will be removed from that batch too.`,
                          )
                        )
                          end.mutate(s.id)
                      }}
                    >
                      End
                    </Button>
                  </>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {holding && (
        <HoldModal
          sub={holding.sub}
          action={holding.action}
          onClose={() => setHolding(null)}
          onDone={(message) => {
            setHolding(null)
            setNotice(message)
            queryClient.invalidateQueries({ queryKey: ['client-subs', clientId] })
            queryClient.invalidateQueries({ queryKey: ['client-invoices', clientId] })
            queryClient.invalidateQueries({ queryKey: ['client-enrollments', clientId] })
            queryClient.invalidateQueries({ queryKey: ['invoices'] })
            queryClient.invalidateQueries({ queryKey: ['roster'] })
          }}
        />
      )}
      {isOpen && (
        <Modal title={editSub ? 'Edit subscription' : 'New subscription'} onClose={() => setEditing(null)}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              save.mutate()
            }}
            className="space-y-4"
          >
            <SelectField label="Service" value={serviceId} onChange={(e) => setServiceId(e.target.value)} required>
              <option value="">Choose a service…</option>
              {services?.items.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} · {s.billing_interval} · {rupees(s.rate)}
                </option>
              ))}
            </SelectField>
            {serviceId && eligible.length > 0 && (
              <SelectField
                label="Pricing option"
                value={pricingOptionId}
                onChange={(e) => setPricingOptionId(e.target.value)}
              >
                <option value="">Base rate</option>
                {eligible.map((p) => {
                  const option = catalog?.find((o) => o.id === p.pricing_option_id)
                  return (
                    <option key={p.pricing_option_id} value={p.pricing_option_id}>
                      {option?.name} · {rupees(p.effective_rate ?? '0')}
                    </option>
                  )
                })}
              </SelectField>
            )}
            <Field label="Start date" type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} required />
            {!pricingOptionId && (
              <div className="grid grid-cols-2 gap-4">
                <Field
                  label="Discount %"
                  type="number"
                  min={0}
                  max={100}
                  step="0.01"
                  value={discount}
                  onChange={(e) => onDiscountChange(e.target.value)}
                  hint="Enter a percentage, or an amount →"
                />
                <Field
                  label="Amount after discount (₹)"
                  type="number"
                  min={0}
                  max={rateNum || undefined}
                  step="1"
                  value={amount}
                  disabled={!serviceId}
                  onChange={(e) => onAmountChange(e.target.value)}
                  hint={serviceId ? '← derives the percentage' : 'Choose a service first'}
                />
              </div>
            )}
            {chosen ? (
              <p className="text-sm text-muted">
                Bills <span className="font-mono">{rupees(chosen.effective_rate ?? '0')}</span> per period.
              </p>
            ) : serviceId ? (
              <p className="text-sm text-muted">
                Bills <span className="font-mono">{rupees(discountEffective)}</span> per period
                {parseFloat(discount) > 0 && (
                  <> ({round2(parseFloat(discount) || 0)}% off {rupees(service?.rate ?? editSub?.rate ?? '0')})</>
                )}
                .
              </p>
            ) : null}
            {editSub && (
              <p className="text-xs text-brown-mid">
                Changes apply to invoices generated from now on — already-issued invoices
                keep their amount.
              </p>
            )}
            <ErrorNote message={error} />
            <div className="flex justify-end gap-3">
              <Button type="button" onClick={() => setEditing(null)}>Cancel</Button>
              <Button intent="accent" type="submit" disabled={save.isPending || !serviceId}>
                {editSub ? 'Save changes' : 'Create subscription'}
              </Button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- enrollments

function EnrollmentsTab({ clientId }: { clientId: string }) {
  const queryClient = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [batchId, setBatchId] = useState('')
  const [startDate, setStartDate] = useState(new Date().toISOString().slice(0, 10))
  const [error, setError] = useState<string | null>(null)
  const [warning, setWarning] = useState<string | null>(null)

  const { data: enrollments } = useQuery({
    queryKey: ['client-enrollments', clientId],
    queryFn: async () => (await api.get<EnrollmentOut[]>(`/clients/${clientId}/enrollments`)).data,
  })
  // Only batches this client is eligible for (matched by active subscription, or open),
  // already schedule-sorted by the API.
  const { data: batches } = useQuery({
    queryKey: ['eligible-batches', clientId],
    queryFn: async () => (await api.get<BatchOut[]>(`/clients/${clientId}/eligible-batches`)).data,
    enabled: adding,
  })

  const add = useMutation({
    mutationFn: async () =>
      (await api.post<EnrollmentOut>('/enrollments', { client_id: clientId, batch_id: batchId, start_date: startDate })).data,
    onSuccess: (d) => {
      setAdding(false)
      setError(null)
      setWarning(d.capacity_warning ?? null)
      queryClient.invalidateQueries({ queryKey: ['client-enrollments', clientId] })
    },
    onError: (e) => setError(errorMessage(e)),
  })

  const remove = useMutation({
    mutationFn: async (enrollmentId: string) => api.delete(`/enrollments/${enrollmentId}`),
    onSuccess: () => {
      setWarning(null)
      queryClient.invalidateQueries({ queryKey: ['client-enrollments', clientId] })
    },
  })

  // One batch per client, so once enrolled the Enrol button is hidden until removed.
  const enrolled = !!enrollments?.length

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <span className="font-mono text-xs text-orange-deep">{warning}</span>
        {!enrolled && <Button intent="accent" onClick={() => setAdding(true)}>Enroll in batch</Button>}
      </div>
      {!enrollments?.length ? (
        <Panel><EmptyState title="No enrollments" /></Panel>
      ) : (
        <Table head={['Batch', 'Code', 'Start date', '']}>
          {enrollments.map((e) => (
            <tr key={e.id}>
              <td className="px-4 py-2.5">
                <Link to={`/operations/batches/${e.batch_id}`} className="text-orange-deep hover:text-orange">
                  {e.batch_name}
                </Link>
              </td>
              <td className="px-4 py-2.5 font-mono text-xs">{e.batch_code}</td>
              <td className="px-4 py-2.5 font-mono text-xs">
                {fullDate(e.start_date)}
                {e.paused && <span className="ml-2 font-sans text-brown-mid">Paused</span>}
              </td>
              <td className="px-4 py-2.5 text-right">
                <Button
                  intent="danger"
                  className="!px-2 !py-1 text-xs"
                  onClick={() => {
                    if (confirm(`Remove from ${e.batch_name}?`)) remove.mutate(e.id)
                  }}
                >
                  Remove
                </Button>
              </td>
            </tr>
          ))}
        </Table>
      )}
      {adding && (
        <Modal title="Enroll in batch" onClose={() => setAdding(false)}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              add.mutate()
            }}
            className="space-y-4"
          >
            <SelectField label="Batch" value={batchId} onChange={(e) => setBatchId(e.target.value)} required>
              <option value="">Choose a batch…</option>
              {batches?.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name} · {b.code} · {b.enrolled_count}/{b.capacity ?? '∞'}
                </option>
              ))}
            </SelectField>
            {batches && batches.length === 0 && (
              <p className="text-xs text-brown-mid">
                No batches match this client's active subscriptions. Add a subscription to a
                batch's service first.
              </p>
            )}
            <Field label="Start date" type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} required />
            <ErrorNote message={error} />
            <div className="flex justify-end gap-3">
              <Button type="button" onClick={() => setAdding(false)}>Cancel</Button>
              <Button intent="accent" type="submit" disabled={add.isPending || !batchId}>Enroll</Button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  )
}
