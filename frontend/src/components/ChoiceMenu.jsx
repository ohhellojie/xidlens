import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { Icon } from '../lib/icons';
import './reportPicker.css';

export default function ChoiceMenu({ label, value, options, onChange, footer, disabled, icon, placeholder, className = 'field-picker' }) {
  const [open, setOpen] = useState(false);
  const root = useRef(null);
  const trigger = useRef(null);
  const menu = useRef(null);
  const id = useId();
  const current = options.find(item => item.value === value);
  const search = useRef({ text: '', time: 0 });

  function close() {
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  }

  useLayoutEffect(() => {
    if (!open) return;
    const popup = menu.current;
    const anchor = trigger.current;
    search.current = { text: '', time: 0 };
    function place() {
      const rect = anchor.getBoundingClientRect();
      popup.style.minWidth = rect.width + 'px';
      popup.style.maxHeight = '';
      const bottom = window.innerHeight - rect.bottom - 16;
      const up = bottom < popup.offsetHeight && rect.top > bottom;
      popup.style.maxHeight = Math.max(80, up ? rect.top - 16 : bottom) + 'px';
      popup.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - popup.offsetWidth - 8)) + 'px';
      popup.style.top = (up ? rect.top - popup.offsetHeight - 6 : rect.bottom + 6) + 'px';
    }
    function scroll(event) {
      if (!popup.contains(event.target)) setOpen(false);
    }
    place();
    window.addEventListener('resize', place);
    document.addEventListener('scroll', scroll, true);
    const target = menu.current.querySelector('[aria-checked=true]') || menu.current.querySelector('button');
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: 'nearest' });
    return () => {
      window.removeEventListener('resize', place);
      document.removeEventListener('scroll', scroll, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const outside = event => {
      if (!root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('focusin', outside);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('focusin', outside);
    };
  }, [open]);

  function handleKeys(event) {
    if (!open) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        setOpen(true);
      }
      return;
    }
    if (event.key === 'Escape') {
      event.stopPropagation();
      event.preventDefault();
      close();
      return;
    }
    if (event.key === 'Tab') {
      close();
      return;
    }
    const buttons = Array.from(menu.current.querySelectorAll('button'));
    const index = buttons.indexOf(event.target);
    let next;
    switch (event.key) {
      case 'Home': next = 0; break;
      case 'End': next = buttons.length - 1; break;
      case 'ArrowDown': next = (index + 1) % buttons.length; break;
      case 'ArrowUp': next = (index + buttons.length - 1) % buttons.length; break;
      default: {
        if (event.key.length !== 1 || event.key === ' ' || event.metaKey || event.ctrlKey || event.altKey) return;
        const text = (event.timeStamp - search.current.time < 800 ? search.current.text : '') + event.key.toLowerCase();
        search.current = { text, time: event.timeStamp };
        next = buttons.findIndex(option => option.dataset.name?.toLowerCase().startsWith(text));
      }
    }
    event.preventDefault();
    buttons[next]?.focus();
  }

  return <div className={'report-picker ' + className} ref={root} onKeyDown={handleKeys}>
    <button ref={trigger} className="report-trigger" disabled={disabled}
      title={current?.title || current?.label} aria-label={label} aria-haspopup="menu" aria-expanded={open}
      aria-controls={open ? id : undefined} aria-describedby={id + '-name'}
      onClick={() => setOpen(!open)}>
      {icon && <Icon name={icon} size={21} />}
      <span id={id + '-name'} className="trunc">{current?.label || placeholder}</span>
      <Icon name="down" size={16} />
    </button>
    {open && <div className="report-menu" ref={menu} id={id} role="menu" aria-label={label}>
      <div className="report-list" role="presentation">
        {options.map(item => {
          const selected = item.value === value;
          return <button key={item.value} role="menuitemradio" aria-checked={selected} tabIndex={-1}
            title={item.title} data-name={item.label}
            onClick={() => { close(); if (!selected) onChange(item.value); }}>
            <span className="report-details">
              <span className="choice-label">
                <span>{item.label}</span>
                {item.counts && <small>{item.counts}</small>}
              </span>
              {item.detail && <small>{item.detail}</small>}
            </span>
            {selected && <Icon name="check" size={19} />}
          </button>;
        })}
      </div>
      {footer && <div className="report-menu-foot" role="presentation">{footer(close)}</div>}
    </div>}
  </div>;
}
