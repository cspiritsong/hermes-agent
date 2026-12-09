import { host } from '@hermes/plugin-sdk'
import { useStore } from '@nanostores/react'
import { useState } from 'react'

import { ActionsContextMenu, ActionsMenu, type MenuKit } from '@/components/ui/actions-menu'
import { Button } from '@/components/ui/button'
import { useI18n } from '@/i18n'
import { MoreVertical, Pencil, Trash2 } from '@/lib/icons'
import { $lastRoster } from '@/plugins/hermes-bots/data'
import { useBots } from '@/plugins/hermes-bots/i18n'
import { $botSections, deleteBotSection, moveBotSection, renameBotSection } from '@/plugins/hermes-bots/user-sections'
import { SectionNameDialog } from '@/plugins/hermes-bots/user-sections-ui'

import { PortalSectionHeader } from './portal-section-header'

interface PortalAgentSectionHeaderProps {
  count: number
  /** The section's record id; null for Unassigned, which is whatever is left over and has no menu. */
  id: null | string
  label: string
  onToggle?: () => void
  open: boolean
  /** The named sections this machine shows, in the order it shows them. */
  siblingIds: readonly string[]
}

/** A Bot Mode section's caption in the redesigned Agents list: the section header, plus the classic Bots
 *  pane's section menu (Rename, Move up, Move down, Delete with Undo) on its ⋯ button and on right-click. */
export function PortalAgentSectionHeader({ id, siblingIds, ...header }: PortalAgentSectionHeaderProps) {
  const b = useBots()
  const { t } = useI18n()
  const roster = useStore($lastRoster)
  const sections = useStore($botSections)
  const [renaming, setRenaming] = useState(false)

  if (!id) {
    return <PortalSectionHeader {...header} />
  }

  // A section is one list across machines, but a machine shows only its own: a move steps over the
  // sections this machine does not show, so it always changes what the list reads.
  const indexOf = (sectionId: string) => sections.findIndex(section => section.id === sectionId)
  const place = siblingIds.indexOf(id)
  const before = place > 0 ? siblingIds[place - 1] : undefined
  const after = place >= 0 ? siblingIds[place + 1] : undefined

  const remove = () => {
    const { members, undo } = deleteBotSection(id, roster)

    // No confirmation: nothing is lost (the agents fall back to Unassigned) and Undo puts the section
    // and its members back, as in the classic pane.
    host.notify({
      action: { label: b.sections.undo, onClick: undo },
      durationMs: 8_000,
      kind: 'info',
      message: b.sections.deleted(header.label, members.length)
    })
  }

  const items = (kit: MenuKit) => (
    <>
      <kit.Item onSelect={() => setRenaming(true)}>
        <Pencil aria-hidden className="size-3.5" />
        {b.sections.rename}
      </kit.Item>
      <kit.Separator />
      <kit.Item disabled={!before} onSelect={() => before && moveBotSection(id, indexOf(before) - indexOf(id))}>
        {b.sections.moveUp}
      </kit.Item>
      <kit.Item disabled={!after} onSelect={() => after && moveBotSection(id, indexOf(after) - indexOf(id))}>
        {b.sections.moveDown}
      </kit.Item>
      <kit.Separator />
      <kit.Item className="text-destructive focus:text-destructive" onSelect={remove} variant="destructive">
        <Trash2 aria-hidden className="size-3.5" />
        {t.common.delete}
      </kit.Item>
    </>
  )

  const options = b.sections.options(header.label)

  return (
    <>
      <ActionsContextMenu ariaLabel={options} items={items}>
        <PortalSectionHeader
          {...header}
          action={
            <ActionsMenu ariaLabel={options} items={items}>
              <Button aria-label={options} className="portal-section-action" size="icon-xs" variant="ghost">
                <MoreVertical aria-hidden />
              </Button>
            </ActionsMenu>
          }
          data-section-id={id}
        />
      </ActionsContextMenu>
      {renaming && (
        <SectionNameDialog
          initialName={header.label}
          mode="rename"
          onOpenChange={open => !open && setRenaming(false)}
          onSubmit={name => renameBotSection(id, name, roster)}
          open
        />
      )}
    </>
  )
}
