import { render } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { App } from '../App'

vi.mock('../../viz', () => ({ Visualizer: () => <canvas data-testid="viz" /> }))

test('mounts the visualizer behind a drag region', () => {
  const { getByTestId, container } = render(<App />)
  expect(getByTestId('viz')).toBeTruthy()
  expect(container.querySelector('.title-bar')).toBeTruthy()
})
