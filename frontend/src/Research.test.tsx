// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { demoConversations, demoDocuments } from './domain'
import { ConversationView } from './Research'

afterEach(cleanup)
const mount = (state = demoConversations[0]) => {
  const select = vi.fn()
  const send = vi.fn()
  render(<ConversationView conversation={state} docs={demoDocuments} scope={['ml']} setScope={vi.fn()} select={select} send={send} retry={vi.fn()} openScope={vi.fn()}/>)
  return {select,send}
}
it('routes an inline citation to the correct source', () => {
  const {select} = mount()
  fireEvent.click(screen.getByRole('button',{name:'Inspect citation 2, page 7'}))
  expect(select).toHaveBeenCalledWith(demoConversations[0].turns[0],2)
})
it('blocks blank submission and sends a composed question', () => {
  const {send} = mount()
  const button = screen.getByRole('button',{name:'Send question'})
  expect((button as HTMLButtonElement).disabled).toBe(true)
  fireEvent.change(screen.getByRole('textbox'),{target:{value:'Read this PDF'}})
  fireEvent.click(button)
  expect(send).toHaveBeenCalledWith('Read this PDF','auto')
})
it('does not render cached evidence on a redacted turn', () => {
  const initial = demoConversations[0]
  mount({...initial,turns:[{...initial.turns[0],status:'redacted',answer:'Private cached answer'}]})
  expect(screen.queryByText('Private cached answer')).toBeNull()
  expect(screen.queryByRole('button',{name:/inspect citation/i})).toBeNull()
  expect(screen.getByText(/no longer available/)).toBeTruthy()
})
