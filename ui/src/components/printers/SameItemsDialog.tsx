// The list of items that look the same on two printers. Those with the same values are marked to join, and one press
// sends every answer.
import { useCallback, useEffect, useState } from 'react'
import { CancelButton, Dialog, ErrorNotice, Loading, SectionLabel, Segmented } from '../ui'
import { errorText, useBusy } from '../../lib/browser'
import { answerQuestions, readQuestions, usePeers, usePrinterNames } from '../../state/peers'
import { QUESTION_KINDS, type Question, type QuestionKind } from '../../state/peers-model'
import { t } from '../../i18n'
import { answerOf, differences, itemName, nameTaken, needsName, picks, presetPick, type Pick } from './same-items'

type Item = { kind: QuestionKind; question: Question }
type Choice = { pick: Pick; name?: string }

const keyOf = ({ kind, question }: Item) => `${kind} ${question.printer} ${question.id}`

export function SameItemsDialog({ onClose }: { onClose: () => void }) {
  const asked = usePeers()?.questions
  // Which kinds have questions, and how many, so the list follows what the other printer's operator answers meanwhile.
  const counts = JSON.stringify(asked ?? {})
  const [items, setItems] = useState<Item[] | null>(null)
  const [choices, setChoices] = useState<Record<string, Choice>>({})
  const [error, setError] = useState('')
  const [busy, whileBusy] = useBusy()
  const printerName = usePrinterNames()

  const read = useCallback(async () => {
    const kinds = QUESTION_KINDS.filter((kind) => kind in (JSON.parse(counts) as object))
    try {
      const lists = await Promise.all(kinds.map(async (kind) => (await readQuestions(kind)).map((question) => ({ kind, question }))))
      // Those that need a choice come first within their kind.
      setItems(lists.flatMap((list) => list.sort((a, b) => Number(!!presetPick(a.question)) - Number(!!presetPick(b.question)))))
    } catch (e) {
      setError(errorText(e))
      setItems((held) => held ?? [])
    }
  }, [counts])
  useEffect(() => void read(), [read])
  // Answered on the other printer meanwhile.
  const done = items?.length === 0 && !error
  useEffect(() => {
    if (done) onClose()
  }, [done, onClose])

  const nameOf = (q: Question) => printerName(q.printer) ?? t('printers.others')
  const choiceOf = (item: Item): Required<Choice> => {
    const { question: q } = item
    const chosen = choices[keyOf(item)]
    return { pick: chosen?.pick ?? presetPick(q), name: chosen?.name ?? `${itemName(q)} ${nameOf(q)}` }
  }
  const choose = (item: Item, choice: Choice) => setChoices((c) => ({ ...c, [keyOf(item)]: { ...c[keyOf(item)], ...choice } }))
  const answers = (items ?? []).flatMap((item) => {
    const { pick, name } = choiceOf(item)
    const answer = answerOf(item.kind, item.question, pick, name)
    return answer ? [{ kind: item.kind, answer }] : []
  })
  const joins = answers.every(({ answer }) => 'join' in answer)

  const submit = () =>
    whileBusy(async () => {
      setError('')
      try {
        for (const kind of QUESTION_KINDS) {
          const mine = answers.filter((a) => a.kind === kind).map((a) => a.answer)
          if (mine.length) await answerQuestions(kind, mine)
        }
        if (answers.length === items?.length) onClose()
      } catch (e) {
        setError(errorText(e))
        await read()
      }
    })

  return (
    <Dialog
      open
      onClose={onClose}
      size="wide"
      title={t('printers.same.title')}
      footer={
        <>
          <CancelButton onClick={onClose} />
          <button className="btn btn-primary" disabled={busy || !answers.length} onClick={() => void submit()}>
            {joins && answers.length ? t('printers.same.join_n', { n: answers.length }) : t('common.save')}
          </button>
        </>
      }
    >
      <div className="grid grid-cols-1 gap-4">
        <ErrorNotice error={error} onClose={() => setError('')} />
        {!items && <Loading />}
        {QUESTION_KINDS.map((kind) => {
          const list = items?.filter((item) => item.kind === kind) ?? []
          return list.length > 0 && (
            <section key={kind}>
              <SectionLabel>{t(`printers.share.${kind}`)}</SectionLabel>
              <div className="grid grid-cols-1 divide-y divide-line">
                {list.map((item) => (
                  <SameItem key={keyOf(item)} item={item} choice={choiceOf(item)} other={nameOf(item.question)} onChoose={(c) => choose(item, c)} />
                ))}
              </div>
            </section>
          )
        })}
      </div>
    </Dialog>
  )
}

function SameItem({ item: { kind, question: q }, choice: { pick, name }, other, onChoose }: { item: Item; choice: Required<Choice>; other: string; onChoose: (c: Choice) => void }) {
  const differ = q.same ? [] : differences(kind, q)
  const label = { join: t('printers.same.join'), mine: t('printers.this_printer'), theirs: other, keep: t('printers.same.keep_both') }
  const taken = nameTaken(q, name)
  return (
    <div className="grid grid-cols-1 gap-2 py-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <span className="min-w-[min(12rem,100%)] flex-1 font-semibold [overflow-wrap:anywhere]">{itemName(q)}</span>
        <Segmented<Pick> label={itemName(q)} value={pick} options={picks(q).map((value) => ({ value, label: label[value] }))} onChange={(p) => onChoose({ pick: p })} />
      </div>
      {!q.same && (
        <div className="grid grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)_minmax(0,1fr)] gap-x-3 gap-y-1 text-[12.5px]">
          {differ.length > 0 ? (
            <>
              <span />
              <span className="lbl">{t('printers.this_printer')}</span>
              <span className="lbl [overflow-wrap:anywhere]">{other}</span>
              {differ.map((d) => (
                <div key={d.label} className="contents [&>*]:[overflow-wrap:anywhere]">
                  <span className="text-ink-2">{d.label}</span>
                  <span className={`num whitespace-pre-line ${pick === 'theirs' ? 'text-ink-3' : 'font-semibold'}`}>{d.mine}</span>
                  <span className={`num whitespace-pre-line ${pick === 'mine' ? 'text-ink-3' : 'font-semibold'}`}>{d.theirs}</span>
                </div>
              ))}
            </>
          ) : (
            <span className="col-span-3 text-ink-3">{t('printers.same.other_differs')}</span>
          )}
        </div>
      )}
      {pick === 'keep' && needsName(kind) && (
        <label className="grid grid-cols-1 gap-1.5">
          <span className="lbl">{t('printers.same.name_for', { name: other })}</span>
          <input className="field max-w-[360px]" value={name} aria-invalid={taken} onChange={(e) => onChoose({ pick, name: e.target.value })} spellCheck={false} />
          {taken && <span className="text-[12px] text-bad">{t('printers.same.name_taken')}</span>}
        </label>
      )}
    </div>
  )
}
