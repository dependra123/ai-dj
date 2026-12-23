# F → G · Visualizer settings

The shell passes three optional React props to `<Visualizer />`. Please consume these in job G so Settings can override quality, switch the background and respect Windows motion preferences. The scaffold accepts a call with props but ignores them.

```ts
quality?: 'Auto' | 'Low' | 'Medium' | 'High' | 'Ultra' // default Auto
backgroundCover?: boolean // default true
reducedMotion?: boolean // pause particles and suppress pulses when true
```

F persists quality and background locally and listens for changes to prefers-reduced-motion. No engine changes needed.
