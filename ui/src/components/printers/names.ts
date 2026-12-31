import { listAnd } from '../../state/box-model'
import type { Named, ShareKind } from '../../state/peers-model'
import { locale, t } from '../../i18n'

/** What tells a printer apart beside its name: its model, unless that is its name, and its address. */
export const printerDetails = ({ name, model, address }: Pick<Named, 'name' | 'model' | 'address'>) => [model !== name && model, address].filter(Boolean).join(' · ')

/** What's shared, by its switches' names, in a sentence. */
export const kindNames = (kinds: ShareKind[]) => listAnd(kinds.map((kind) => t(`printers.share.${kind}`).toLocaleLowerCase(locale())))
