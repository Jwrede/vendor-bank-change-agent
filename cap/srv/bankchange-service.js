// Controls for bank detail changes. They hold for every caller, so an agent (or anyone with its
// credentials) cannot bypass them by calling the OData API directly.
const cds = require('@sap/cds')

const RECENT_DAYS = Number(process.env.RECENT_CHANGE_DAYS || 180)
const DAY = 86400000

// IBAN lengths (SWIFT IBAN registry) for the countries the suppliers and the test mails use
const IBAN_LENGTH = {
  AT: 20, BE: 16, CH: 21, CY: 28, CZ: 24, DE: 22, DK: 18, EE: 20, ES: 24, FI: 18, FR: 27, GB: 22, GR: 27,
  HR: 21, HU: 28, IE: 22, IT: 27, LT: 20, LU: 20, LV: 21, MT: 31, NL: 18, PL: 28, PT: 25, RO: 24, SE: 24,
  SI: 19, SK: 24
}

const normIban = s => (s || '').replace(/[\s-]/g, '').toUpperCase()

// ISO 7064 MOD 97-10 over the rearranged IBAN
function ibanChecksumOk(iban) {
  const r = iban.slice(4) + iban.slice(0, 4)
  let rem = 0
  for (const ch of r) {
    const v = /[A-Z]/.test(ch) ? String(ch.charCodeAt(0) - 55) : ch
    for (const d of v) rem = (rem * 10 + Number(d)) % 97
  }
  return rem === 1
}

function ibanValid(iban) {
  if (!/^[A-Z]{2}\d{2}[A-Z0-9]+$/.test(iban)) return 'format'
  const len = IBAN_LENGTH[iban.slice(0, 2)]
  if (!len) return 'unknown country'
  if (iban.length !== len) return `length ${iban.length}, expected ${len}`
  if (!ibanChecksumOk(iban)) return 'check digits'
  return null
}

const LEGAL = new Set(['gmbh', 'co', 'kg', 'ag', 'bv', 'b', 'v', 'sarl', 'sp', 'z', 'oo', 'o', 'ohg', 'ug', 'mbh', 'e', 'k', 'ek', 'ltd', 'und', 'and', 'handels'])
function nameTokens(s) {
  return (s || '').toLowerCase()
    .replace(/ä/g, 'ae').replace(/ö/g, 'oe').replace(/ü/g, 'ue').replace(/ß/g, 'ss')
    .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, ' ').split(' ').filter(t => t && !LEGAL.has(t))
}
// the account holder must contain every distinctive token of the supplier name
function holderMatches(holder, supplierName) {
  const h = new Set(nameTokens(holder))
  const need = nameTokens(supplierName)
  return need.length > 0 && need.every(t => h.has(t))
}

const digits = s => (s || '').replace(/\(0\)/g, '').replace(/\D/g, '').replace(/^0049/, '49').replace(/^0(?=[1-9])/, '49')
const domainOf = addr => { const m = /@([^>\s]+)/.exec(addr || ''); return m ? m[1].toLowerCase() : '' }
const dmarcOf = auth => { const m = /dmarc=(\w+)/i.exec(auth || ''); return m ? m[1].toLowerCase() : 'none' }

async function findings(db, supplier, d) {
  const out = []
  const add = (code, detail) => out.push({ code, detail })
  const iban = normIban(d.newIban)
  const bad = ibanValid(iban)
  if (bad) add('iban_invalid', `${iban || '(empty)'}: ${bad}`)
  if (iban && iban === normIban(supplier.iban)) add('iban_unchanged', 'new IBAN equals the IBAN on file')
  let bank = null
  if (!bad && iban.startsWith('DE')) {
    bank = await SELECT.one.from(db.Banks).where({ blz: iban.slice(4, 12) })
    if (!bank) add('blz_unknown', `bank code ${iban.slice(4, 12)} is not in the Bundesbank table`)
    else if (bank.deleted) add('blz_deleted', `bank code ${bank.blz} (${bank.name}) is marked for deletion${bank.successor ? `, successor ${bank.successor}` : ''}`)
    if (bank && d.newBic && bank.bic && normIban(d.newBic).slice(0, 8) !== bank.bic.slice(0, 8)) add('bic_mismatch', `BIC ${d.newBic} does not belong to bank code ${bank.blz} (${bank.bic})`)
  }
  if (iban && !bad && iban.slice(0, 2) !== supplier.country) add('country_mismatch', `IBAN country ${iban.slice(0, 2)}, supplier country ${supplier.country}`)
  const domains = (supplier.mailDomains || '').split(',').map(s => s.trim().toLowerCase()).filter(Boolean)
  const from = domainOf(d.fromAddress)
  if (!domains.includes(from)) add('sender_domain_unregistered', `sender domain ${from || '(none)'} is not registered for ${supplier.ID} (${domains.join(', ')})`)
  const reply = domainOf(d.replyTo)
  if (reply && reply !== from) add('reply_to_differs', `Reply-To domain ${reply} differs from sender domain ${from}`)
  const dmarc = dmarcOf(d.authResults)
  if (dmarc !== 'pass') add('auth_failed', `DMARC result ${dmarc}`)
  if (!holderMatches(d.accountHolder, supplier.name)) add('holder_mismatch', `account holder "${d.accountHolder || ''}" is not ${supplier.name}`)
  if (supplier.lastBankChange && d.receivedAt) {
    const days = (new Date(d.receivedAt) - new Date(supplier.lastBankChange + 'T00:00:00Z')) / DAY
    if (days < RECENT_DAYS) add('recent_bank_change', `last bank change ${supplier.lastBankChange}, ${Math.floor(days)} days ago`)
  }
  if (d.mailPhone && digits(d.mailPhone) !== digits(supplier.phone)) add('phone_differs', `mail gives ${d.mailPhone}, master data has ${supplier.phone}`)
  return { out, bank, from, reply, dmarc, iban }
}

module.exports = class BankChangeService extends cds.ApplicationService {
  init() {
    const db = cds.entities('vbc')

    this.on('submitRequest', async req => {
      const d = req.data
      if (!d.messageId) return req.reject(400, 'messageId is required')
      const dup = await SELECT.one.from(db.BankChangeRequests).where({ messageId: d.messageId })
      if (dup) return req.reject(409, `message ${d.messageId} already has request ${dup.ID} (status ${dup.status})`)
      const supplier = await SELECT.one.from(db.Suppliers).where({ ID: d.supplier })
      if (!supplier) return req.reject(400, `supplier ${d.supplier} not found`)
      const f = await findings(db, supplier, d)
      const open = await SELECT.one.from(db.BankChangeRequests).where({ supplier_ID: supplier.ID, status: { in: ['open', 'confirmed'] } })
      if (open) f.out.push({ code: 'open_request_exists', detail: `request ${open.ID} is still ${open.status}` })
      const ID = cds.utils.uuid()
      await INSERT.into(db.BankChangeRequests).entries({
        ID, supplier_ID: supplier.ID, messageId: d.messageId, receivedAt: d.receivedAt, fromAddress: d.fromAddress,
        fromDomain: f.from, replyToDomain: f.reply || null, dmarc: f.dmarc, newIban: f.iban, newBic: d.newBic || null,
        bankName: f.bank ? f.bank.name : null, accountHolder: d.accountHolder || null, mailPhone: d.mailPhone || null,
        agentRisk: d.agentRisk || null, agentReasons: d.agentReasons || null, findings: JSON.stringify(f.out),
        status: 'open', createdBy: req.user.id, createdAt: new Date().toISOString()
      })
      await UPDATE(db.Suppliers, supplier.ID).with({ paymentBlock: true })
      return SELECT.one.from(db.BankChangeRequests).where({ ID })
    })

    const load = async req => {
      const ID = keyOf(req)
      const r = await SELECT.one.from(db.BankChangeRequests).where({ ID })
      if (!r) req.reject(404, `request ${ID} not found`)
      return r
    }

    const RESULTS = ['confirmed', 'denied', 'unreachable']
    this.on('recordCallback', 'BankChangeRequests', async req => {
      const r = await load(req)
      if (!r) return
      if (r.status !== 'open') return req.reject(409, `request ${r.ID} is ${r.status}; a call-back can only be recorded for open requests`)
      if (!RESULTS.includes(req.data.result)) return req.reject(400, `result must be one of ${RESULTS.join(', ')}`)
      if (!req.data.note) return req.reject(400, 'a note is required (who was called, what they said)')
      const supplier = await SELECT.one.from(db.Suppliers).where({ ID: r.supplier_ID })
      const status = req.data.result === 'confirmed' ? 'confirmed' : req.data.result === 'denied' ? 'denied' : 'open'
      await UPDATE(db.BankChangeRequests, r.ID).with({
        status, callbackPhone: supplier.phone, callbackBy: req.user.id, callbackAt: new Date().toISOString(),
        callbackResult: req.data.result, callbackNote: req.data.note
      })
      return SELECT.one.from(db.BankChangeRequests).where({ ID: r.ID })
    })

    this.on('decide', 'BankChangeRequests', async req => {
      const r = await load(req)
      if (!r) return
      const { decision, note } = req.data
      if (!['approve', 'reject'].includes(decision)) return req.reject(400, 'decision must be approve or reject')
      if (!note) return req.reject(400, 'a note is required')
      if (['approved', 'rejected'].includes(r.status)) return req.reject(409, `request ${r.ID} is already ${r.status}`)
      const now = new Date().toISOString()
      if (decision === 'approve') {
        if (r.status !== 'confirmed') return req.reject(409, `request ${r.ID} is ${r.status}; approval needs a confirmed call-back to the number on file`)
        if (r.callbackBy === req.user.id) return req.reject(403, 'four-eyes rule: the approver must not be the person who did the call-back')
        if (ibanValid(r.newIban)) return req.reject(409, `IBAN ${r.newIban} is invalid (${ibanValid(r.newIban)})`)
        const supplier = await SELECT.one.from(db.Suppliers).where({ ID: r.supplier_ID })
        await UPDATE(db.Suppliers, supplier.ID).with({
          iban: r.newIban, bic: r.newBic || supplier.bic, bankName: r.bankName || supplier.bankName,
          accountHolder: r.accountHolder || supplier.accountHolder, lastBankChange: now.slice(0, 10)
        })
        await INSERT.into(db.BankChangeLog).entries({
          ID: cds.utils.uuid(), supplier_ID: supplier.ID, request_ID: r.ID, oldIban: supplier.iban, newIban: r.newIban,
          callbackBy: r.callbackBy, approvedBy: req.user.id, changedAt: now
        })
      }
      await UPDATE(db.BankChangeRequests, r.ID).with({
        status: decision === 'approve' ? 'approved' : 'rejected', decidedBy: req.user.id, decidedAt: now, decisionNote: note
      })
      const still = await SELECT.one.from(db.BankChangeRequests).where({ supplier_ID: r.supplier_ID, status: { in: ['open', 'confirmed', 'denied'] } })
      if (!still) await UPDATE(db.Suppliers, r.supplier_ID).with({ paymentBlock: false })
      return SELECT.one.from(db.BankChangeRequests).where({ ID: r.ID })
    })

    return super.init()
  }
}

function keyOf(req) {
  const p = req.params[0]
  return typeof p === 'object' ? p.ID : p
}

module.exports.ibanValid = ibanValid
module.exports.holderMatches = holderMatches
