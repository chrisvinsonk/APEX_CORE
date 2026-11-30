import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { App } from '../src/App';

describe('APEX frontend scaffold', () => {
  it('renders the accessible application shell', () => {
    render(<App />);

    expect(screen.getByRole('heading', { name: /APEX/i })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Stage 0 foundation');
  });

  it('does not render an empty root', () => {
    const { container } = render(<App />);
    expect(container.textContent?.trim()).not.toBe('');
  });
});
