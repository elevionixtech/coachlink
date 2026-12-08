import { useState } from 'react'
import { Link } from 'react-router-dom'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '../api/client'
import type { BatchOut, ClientIn, ClientOut, Page, ServiceOut } from '../api/types'
import { GENDERS, LEAD_SOURCES, LIFECYCLE_STAGES } from '../api/types'
import { useAuth } from '../store/auth'
import { rupees } from '../lib/format'
import {
  Badge, Button, ErrorNote, Field, Modal, EmptyState, MultiSelect, Panel, SealHeading,
  SelectField, Spinner, Table, TextArea, statusTone,
} from '../components/ui'

export function ClientForm({
  initial,
  onSaved,
  onClose,
}: {
  initial?: ClientOut
  onSaved: () => void
  onClose: () => void
}) {
  const [form, setForm] = useState<Partial<ClientIn>>({
    name: initial?.name ?? '',
    name_hint: initial?.name_hint ?? '',
    phone: initial?.phone ?? '',
    email: initial?.email ?? '',
    gender: initial?.gender ?? null,
    date_of_birth: initial?.date_of_birth ?? null,
    joining_date: initial?.joining_date ?? null,
    lead_source: initial?.lead_source ?? null,
    lifecycle_stage: initial?.lifecycle_stage ?? 'Lead',
    company_name: initial?.company_name ?? '',
    gstin: initial?.gstin ?? '',
    company_contact: initial?.company_contact ?? '',
    address: initial?.address ?? '',
    work: initial?.work ?? '',
    description: initial?.description ?? '',
    do_not_contact: initial?.do_not_contact ?? false,
    do_not_email: initial?.do_not_email ?? false,
    do_not_call: initial?.do_not_call ?? false,
  })
  const [error, setError] = useState<string | null>(null)
  const set = (k: keyof ClientIn, v: unknown) => setForm((f) => ({ ...f, [k]: v }))

  const save = useMutation({
    mutationFn: async () => {
      const body = { ...form, gender: form.gender || null, lead_source: form.lead_source || null, date_of_birth: form.date_of_birth || null, joining_date: form.joining_date || null }
      if (initial) await api.patch(`/clients/${initial.id}`, body)
      else await api.post('/clients', body)
    },
    onSuccess: onSaved,
    onError: (e) => setError(errorMessage(e)),
  })

  return (
    <Modal title={initial ? 'Edit client' : 'New client'} onClose={onClose} wide>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate()
        }}
        className="space-y-4"
      >
        <div className="grid grid-cols-2 gap-4">
          <Field label="Name" required value={form.name ?? ''} onChange={(e) => set('name', e.target.value)} />
          <Field label="Name hint" value={form.name_hint ?? ''} onChange={(e) => set('name_hint', e.target.value)} placeholder="Marathon runner" />
          <Field label="Phone" value={form.phone ?? ''} onChange={(e) => set('phone', e.target.value)} />
          <Field label="Email" type="email" value={form.email ?? ''} onChange={(e) => set('email', e.target.value)} />
          <SelectField label="Gender" value={form.gender ?? ''} onChange={(e) => set('gender', e.target.value || null)}>
            <option value="">—</option>
            {GENDERS.map((g) => <option key={g}>{g}</option>)}
          </SelectField>
          <Field label="Date of birth" type="date" value={form.date_of_birth ?? ''} onChange={(e) => set('date_of_birth', e.target.value || null)} />
          <Field label="Joining date" type="date" value={form.joining_date ?? ''} onChange={(e) => set('joining_date', e.target.value || null)} hint="When the client joined" />
          <SelectField label="Lead source" value={form.lead_source ?? ''} onChange={(e) => set('lead_source', e.target.value || null)}>
            <option value="">—</option>
            {LEAD_SOURCES.map((s) => <option key={s}>{s}</option>)}
          </SelectField>
          <SelectField label="Lifecycle stage" value={form.lifecycle_stage ?? 'Lead'} onChange={(e) => set('lifecycle_stage', e.target.value)}>
            {LIFECYCLE_STAGES.map((s) => <option key={s}>{s}</option>)}
          </SelectField>
          <Field label="Work" value={form.work ?? ''} onChange={(e) => set('work', e.target.value)} />
          <Field label="GSTIN" value={form.gstin ?? ''} onChange={(e) => set('gstin', e.target.value)} className="[&>input]:font-mono" hint="GST number, if the client has one" />
          <Field label="Company name" value={form.company_name ?? ''} onChange={(e) => set('company_name', e.target.value)} />
          <Field label="Company contact" value={form.company_contact ?? ''} onChange={(e) => set('company_contact', e.target.value)} />
        </div>
        <Field label="Address" value={form.address ?? ''} onChange={(e) => set('address', e.target.value)} />
        <TextArea label="Description" value={form.description ?? ''} onChange={(e) => set('description', e.target.value)} />
        <div className="flex gap-6">
          {(['do_not_contact', 'do_not_email', 'do_not_call'] as const).map((k) => (
            <label key={k} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={!!form[k]} onChange={(e) => set(k, e.target.checked)} className="accent-orange" />
              {k.replaceAll('_', ' ').replace('do not', 'Do not')}
            </label>
          ))}
        </div>
        <ErrorNote message={error} />
        <div className="flex justify-end gap-3">
          <Button type="button" onClick={onClose}>Cancel</Button>
          <Button intent="accent" type="submit" disabled={save.isPending}>
            {initial ? 'Save changes' : 'Create client'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

export default function Clients() {
  const [q, setQ] = useState('')
  const [stage, setStage] = useState('')
  const [activeOnly, setActiveOnly] = useState(false)
  const [batchIds, setBatchIds] = useState<string[]>([])
  const [serviceIds, setServiceIds] = useState<string[]>([])
  const [creating, setCreating] = useState(false)
  const queryClient = useQueryClient()
  const isAdmin = useAuth((s) => s.user?.role === 'admin')

  // Options for the batch/subscription filters.
  const { data: batchOpts } = useQuery({
    queryKey: ['batches', ''],
    queryFn: async () => (await api.get<Page<BatchOut>>('/batches', { params: { limit: 200 } })).data,
  })
  const { data: serviceOpts } = useQuery({
    queryKey: ['services', '', ''],
    queryFn: async () => (await api.get<Page<ServiceOut>>('/services', { params: { limit: 200 } })).data,
  })

  // The same filters drive the list and the admin subscription total.
  const filters = {
    q: q || undefined,
    lifecycle_stage: stage || undefined,
    active_subscribers: activeOnly || undefined,
    batch_ids: batchIds.length ? batchIds : undefined,
    service_ids: serviceIds.length ? serviceIds : undefined,
  }
  const filterKey = [q, stage, activeOnly, batchIds, serviceIds]

  // Active-subscription total for the filtered clients — admin only (endpoint 403s staff).
  const { data: subTotal } = useQuery({
    queryKey: ['clients-subscription-total', ...filterKey],
    queryFn: async () =>
      (await api.get<{ total: string; active_subscriptions: number }>('/clients/subscription-total', { params: filters })).data,
    enabled: isAdmin,
    placeholderData: keepPreviousData,
  })

  const { data, isLoading } = useQuery({
    queryKey: ['clients', ...filterKey],
    queryFn: async () => (await api.get<Page<ClientOut>>('/clients', { params: filters })).data,
    // Keep the current rows on screen while a filter change refetches, so the table —
    // and the header filter dropdown the user is clicking in — never unmounts.
    placeholderData: keepPreviousData,
  })

  // Column-header filters live in the table, so keep the table visible whenever any
  // filter is active — even with no matches — or the user can't clear them.
  const anyFilter = !!(q || stage || activeOnly || batchIds.length || serviceIds.length)

  return (
    <div>
      <div className="flex items-start justify-between">
        <SealHeading eyebrow="CRM">Clients</SealHeading>
        <div className="flex items-start gap-5">
          {isAdmin && subTotal && (
            <div className="text-right">
              <div className="eyebrow">Subscriptions total</div>
              <div className="font-mono text-lg">{rupees(subTotal.total)}</div>
              <div className="font-mono text-xs text-brown-mid">
                {subTotal.active_subscriptions} active
              </div>
            </div>
          )}
          <Button intent="accent" onClick={() => setCreating(true)}>Add client</Button>
        </div>
      </div>

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search name, hint, phone or email"
          className="w-72 rounded-[4px] border border-gold-soft bg-white px-3 py-2 text-sm"
        />
        <select
          value={stage}
          onChange={(e) => setStage(e.target.value)}
          className="rounded-[4px] border border-gold-soft bg-white px-3 py-2 text-sm"
        >
          <option value="">All stages</option>
          {LIFECYCLE_STAGES.map((s) => <option key={s}>{s}</option>)}
        </select>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={activeOnly}
            onChange={(e) => setActiveOnly(e.target.checked)}
            className="accent-orange"
          />
          Active subscribers
        </label>
        {data?.total != null && (
          <span className="ml-auto font-mono text-sm text-brown-mid">
            {data.total} {data.total === 1 ? 'client' : 'clients'}
          </span>
        )}
      </div>

      {isLoading ? (
        <Spinner />
      ) : !anyFilter && !data?.items.length ? (
        <Panel>
          <EmptyState
            title="No clients found"
            hint="Add your first client to get started."
            action={<Button intent="accent" onClick={() => setCreating(true)}>Add client</Button>}
          />
        </Panel>
      ) : (
        <Table
          head={[
            'Name',
            'Contact',
            'Stage',
            <MultiSelect
              key="subs"
              variant="header"
              label="Subscriptions"
              selected={serviceIds}
              onChange={setServiceIds}
              options={(serviceOpts?.items ?? []).map((s) => ({ value: s.id, label: `${s.name} · ${s.sku}` }))}
            />,
            <MultiSelect
              key="batch"
              variant="header"
              label="Batch"
              selected={batchIds}
              onChange={setBatchIds}
              options={(batchOpts?.items ?? []).map((b) => ({ value: b.id, label: `${b.name} · ${b.code}` }))}
            />,
            'Preferences',
          ]}
        >
          {!data?.items.length && (
            <tr>
              <td colSpan={6} className="px-4 py-6 text-center text-sm text-brown-mid">
                No clients match these filters.
              </td>
            </tr>
          )}
          {data?.items.map((c) => (
            <tr key={c.id}>
              <td className="px-4 py-2.5">
                <Link to={`/clients/${c.id}`} className="font-medium text-orange-deep hover:text-orange">
                  {c.name}
                </Link>
                {c.name_hint && <div className="text-xs text-brown-mid">{c.name_hint}</div>}
              </td>
              <td className="px-4 py-2.5 font-mono text-xs">
                {c.phone ?? '—'}
                <div className="text-brown-mid">{c.email ?? ''}</div>
              </td>
              <td className="px-4 py-2.5"><Badge tone={statusTone(c.lifecycle_stage)}>{c.lifecycle_stage}</Badge></td>
              <td className="px-4 py-2.5 text-xs">
                {c.active_services.length ? (
                  c.active_services.join(', ')
                ) : (
                  <span className="text-brown-mid">—</span>
                )}
              </td>
              <td className="px-4 py-2.5 text-xs">
                {c.batch_name ? (
                  <>
                    {c.batch_name}
                    {c.batch_code && <span className="font-mono text-brown-mid"> · {c.batch_code}</span>}
                  </>
                ) : (
                  <span className="text-brown-mid">—</span>
                )}
              </td>
              <td className="px-4 py-2.5 text-xs text-orange-deep">
                {[c.do_not_contact && 'No contact', c.do_not_email && 'No email', c.do_not_call && 'No calls']
                  .filter(Boolean)
                  .join(' · ') || <span className="text-brown-mid">—</span>}
              </td>
            </tr>
          ))}
        </Table>
      )}

      {creating && (
        <ClientForm
          onClose={() => setCreating(false)}
          onSaved={() => {
            setCreating(false)
            queryClient.invalidateQueries({ queryKey: ['clients'] })
          }}
        />
      )}
    </div>
  )
}
