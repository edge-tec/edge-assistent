"""Real-Time Hands-Free Bidirectional Bangla Voice Assistant UI (Edge Assistant — Web Audio VAD + MediaRecorder)."""

from __future__ import annotations

from pathlib import Path
import hashlib
from html import escape
from math import sin, cos, pi
import os
from typing import Callable

import streamlit as st

from config.settings import Settings
from database.db import VideoBrainDB
from modules.voice_agent import BanglaVoiceAgent

def _voice_orb():
    # Interleaved curves form the ribbon and the two receding wave fronts.
    paths = []
    for i in range(65):
        t = i/64
        a = pi*t
        x, y = 106*sin(a), 106*cos(a)
        if i % 2 == 0:
            paths.append(f'<path d="M-420 110 Q-160 {12+180*t} 4 110 T216 110 Q335 {20+158*t} 510 120" opacity=".14" stroke-width=".7"/>')
        paths.append(f'<path d="M{110-x:.2f} {110-y:.2f} C{110-x*.32:.2f} {110-y+x*1.33:.2f} {110+x*.32:.2f} {110-y-x*1.33:.2f} {110+x:.2f} {110-y:.2f}" stroke-width="2.45"/>')
    return ('<svg viewBox="0 0 220 220" aria-hidden="true"><defs>'
            '<linearGradient id="waveInk" x1="0" y1="0" x2="1" y2="1">'
            '<stop stop-color="#41cfff"/><stop offset=".32" stop-color="#0255ff"/>'
            '<stop offset=".58" stop-color="#5132ed"/><stop offset="1" stop-color="#29bfff"/>'
            '</linearGradient></defs><g fill="none" stroke="url(#waveInk)">'
            + "".join(paths) + '</g></svg>')


LIVE_VOICE_WIDGET_HTML = """
<!DOCTYPE html>
<html lang="bn">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
<meta name="theme-color" content="#0E1117" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
<meta name="apple-mobile-web-app-title" content="Edge AI" />
<link rel="manifest" href="/manifest.webmanifest" />
<link rel="apple-touch-icon" href="/pwa/apple-touch-icon.png" />
<title>Edge Assistant — Live Bangla Voice</title>
<style>
  :root {
    color-scheme: dark;
    accent-color: #6366F1;
    --bg: #080B12;
    --surface: rgba(15, 20, 32, 0.88);
    --surface-2: rgba(23, 30, 46, 0.92);
    --surface-hover: rgba(34, 44, 68, 0.95);
    --border: rgba(148, 163, 184, 0.16);
    --border-strong: rgba(148, 163, 184, 0.30);
    --text: #F8FAFC;
    --text-soft: #CBD5E1;
    --muted: #94A3B8;
    --accent: #6366F1;
    --accent-cyan: #38BDF8;
    --emerald: #10B981;
    --amber: #F59E0B;
    --rose: #F43F5E;
    --violet: #A855F7;
  }
  body.theme-light {
    color-scheme: light;
    --bg: #F4F7FB;
    --surface: rgba(255, 255, 255, 0.94);
    --surface-2: #FFFFFF;
    --surface-hover: #EEF2FF;
    --border: rgba(15, 23, 42, 0.11);
    --border-strong: rgba(79, 70, 229, 0.34);
    --text: #0F172A;
    --text-soft: #334155;
    --muted: #64748B;
    background: #F4F7FB !important;
    color: #0F172A !important;
  }
  body.theme-light .stage {
    background:
      radial-gradient(640px circle at 50% 0%, rgba(79, 70, 229, 0.10), transparent 60%),
      radial-gradient(480px circle at 85% 20%, rgba(14, 165, 233, 0.08), transparent 55%),
      linear-gradient(180deg, #FFFFFF 0%, #F8FAFC 100%) !important;
    box-shadow: 0 20px 50px rgba(15, 23, 42, 0.08) !important;
    border-color: rgba(15, 23, 42, 0.10) !important;
  }
  body.theme-light .title {
    background: linear-gradient(90deg, #312E81, #4F46E5, #0284C7);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
  }
  body.theme-light .studio-select,
  body.theme-light .barge-toggle,
  body.theme-light .chip,
  body.theme-light .btn-tool,
  body.theme-light .text-bar input,
  body.theme-light .memory-panel,
  body.theme-light .mem-add input,
  body.theme-light .mem-add select,
  body.theme-light #draftsFolderList,
  body.theme-light #draftDetailBox,
  body.theme-light #draftEditTitle,
  body.theme-light #draftEditContent {
    background: #FFFFFF !important;
    color: #0F172A !important;
    border-color: rgba(15, 23, 42, 0.14) !important;
  }
  body.theme-light .msg-u {
    background: #EEF2FF !important;
    color: #1E1B4B !important;
  }
  body.theme-light .msg-b {
    background: #FFFFFF !important;
    color: #0F172A !important;
    border-color: rgba(79, 70, 229, 0.22) !important;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.05);
  }
  body.theme-light .conn-pill {
    background: #F1F5F9 !important;
    color: #334155 !important;
  }
  * {
    box-sizing: border-box;
    font-family: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans Bengali", system-ui, sans-serif;
  }
  ::selection { background: rgba(99, 102, 241, 0.38); color: #FFFFFF; }
  html, body {
    margin: 0;
    padding: 0;
    background: transparent;
    color: var(--text);
    scrollbar-color: rgba(148, 163, 184, 0.45) rgba(15, 20, 32, 0.6);
  }
  :where(button, select, input, a):focus-visible {
    outline: 2px solid #818CF8;
    outline-offset: 2px;
  }
  .ic {
    width: 17px;
    height: 17px;
    flex-shrink: 0;
    stroke: currentColor;
    fill: none;
    stroke-width: 1.85;
    stroke-linecap: round;
    stroke-linejoin: round;
    vertical-align: middle;
  }
  .ic-sm { width: 15px; height: 15px; }
  .ic-orb { width: 42px; height: 42px; stroke: #FFFFFF; fill: none; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; filter: drop-shadow(0 0 14px rgba(255,255,255,0.65)); }

  .stage {
    position: relative;
    background:
      radial-gradient(640px circle at 50% 0%, rgba(99, 102, 241, 0.22), transparent 62%),
      radial-gradient(480px circle at 85% 20%, rgba(56, 189, 248, 0.12), transparent 55%),
      linear-gradient(180deg, #0D121F 0%, #090D16 100%);
    border: 1px solid var(--border);
    border-radius: 28px;
    padding: 20px 22px 24px 22px;
    text-align: center;
    box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.06);
  }

  .top-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding-bottom: 14px;
    margin-bottom: 14px;
    border-bottom: 1px solid rgba(148, 163, 184, 0.12);
  }
  .brand-pill {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-weight: 700;
    font-size: 0.92rem;
    letter-spacing: -0.01em;
    color: var(--text);
  }
  .brand-icon {
    width: 30px;
    height: 30px;
    border-radius: 10px;
    background: linear-gradient(135deg, #6366F1, #38BDF8);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    color: #fff;
    box-shadow: 0 4px 14px rgba(99, 102, 241, 0.45);
  }
  .top-meta {
    display: inline-flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .conn-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 11px;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 500;
    background: rgba(16, 185, 129, 0.12);
    color: #6EE7B7;
    border: 1px solid rgba(16, 185, 129, 0.28);
  }

  .orb-btn {
    position: relative;
    width: 126px;
    height: 126px;
    margin: 4px auto 12px auto;
    border: none;
    background: transparent;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    border-radius: 50%;
  }
  .orb-ring {
    position: absolute;
    inset: -12px;
    border-radius: 50%;
    background: conic-gradient(from 0deg, #6366F1, #A855F7, #38BDF8, #10B981, #6366F1);
    filter: blur(22px);
    opacity: 0.55;
    animation: spin 8s linear infinite, pulse 3.2s ease-in-out infinite;
  }
  .stage.listening .orb-ring { opacity: 0.92; filter: blur(24px); animation: spin 3.2s linear infinite, pulse 1.2s ease-in-out infinite; }
  .stage.recording .orb-ring { opacity: 1.0; background: conic-gradient(from 0deg, #F43F5E, #F59E0B, #A855F7, #6366F1, #F43F5E); animation: spin 1.8s linear infinite, pulse 0.85s ease-in-out infinite; }
  .stage.thinking .orb-ring { opacity: 0.92; background: conic-gradient(from 0deg, #F59E0B, #6366F1, #38BDF8, #F59E0B); animation: spin 1.5s linear infinite; }
  .stage.speaking .orb-ring { opacity: 1.0; background: conic-gradient(from 0deg, #10B981, #38BDF8, #6366F1, #A855F7, #10B981); animation: spin 2.2s linear infinite, pulse 0.95s ease-in-out infinite; }

  .orb-core {
    position: relative;
    width: 102px;
    height: 102px;
    border-radius: 50%;
    background: radial-gradient(circle at 32% 26%, #93C5FD 0%, #6366F1 40%, #4F46E5 72%, #1E1B4B 100%);
    box-shadow: inset 0 1px 20px rgba(255,255,255,0.38), 0 10px 32px rgba(99,102,241,0.52);
    border: 1px solid rgba(255,255,255,0.22);
    display: flex;
    align-items: center;
    justify-content: center;
    transition: transform 0.2s ease;
  }
  .orb-btn:hover .orb-core { transform: scale(1.04); }

  h1.title {
    font-size: clamp(1.32rem, 3.2vw, 1.72rem);
    font-weight: 700;
    letter-spacing: -0.02em;
    background: linear-gradient(90deg, #F8FAFC 0%, #A5B4FC 52%, #7DD3FC 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    margin: 0 0 6px 0;
  }
  .status {
    color: var(--text-soft);
    font-size: 0.93rem;
    min-height: 22px;
    margin-bottom: 10px;
  }
  .wave-wrap {
    width: min(360px, 92%);
    height: 40px;
    margin: 0 auto 14px auto;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  #waveCanvas { width: 100%; height: 40px; display: block; }

  .primary-voice-row {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    justify-content: center;
    margin-bottom: 14px;
  }
  .controls {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    justify-content: center;
    margin-bottom: 14px;
  }
  .btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    border: 1px solid transparent;
    border-radius: 14px;
    padding: 10px 18px;
    font-size: 0.89rem;
    font-weight: 600;
    cursor: pointer;
    min-height: 44px;
    transition: transform 0.14s ease, box-shadow 0.14s ease, background 0.14s ease, border-color 0.14s ease;
  }
  .btn:hover { transform: translateY(-1px); }
  .btn:active { transform: translateY(0); }

  .btn-live-call {
    background: linear-gradient(135deg, #059669 0%, #0EA5E9 100%);
    color: #FFFFFF;
    font-weight: 700;
    padding: 11px 22px;
    box-shadow: 0 8px 24px rgba(16, 185, 129, 0.30);
  }
  .btn-live-call:hover { box-shadow: 0 10px 28px rgba(14, 165, 233, 0.40); }
  .btn-start {
    background: linear-gradient(135deg, #4F46E5 0%, #7C3AED 100%);
    color: #FFFFFF;
    padding: 11px 20px;
    box-shadow: 0 8px 22px rgba(99, 102, 241, 0.30);
  }
  .btn-send { background: rgba(16, 185, 129, 0.16); color: #6EE7B7; border-color: rgba(16, 185, 129, 0.40); display: none; }
  .btn-interrupt { background: linear-gradient(135deg, #F59E0B, #EF4444); color: #0B0F19; font-weight: 700; display: none; }
  .btn-stop { background: rgba(244, 63, 94, 0.16); color: #FDA4AF; border-color: rgba(244, 63, 94, 0.40); display: none; }

  .btn-tool {
    background: var(--surface-2);
    color: var(--text-soft);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 8px 14px;
    font-size: 0.84rem;
    font-weight: 500;
    min-height: 40px;
  }
  .btn-tool:hover { background: var(--surface-hover); border-color: var(--border-strong); color: #FFFFFF; }
  .btn-tool.amber .ic { color: #FBBF24; }
  .btn-tool.emerald .ic { color: #34D399; }
  .btn-tool.violet .ic { color: #C084FC; }
  .btn-tool.cyan .ic { color: #38BDF8; }
  .btn-tool.indigo .ic { color: #818CF8; }

  .studio-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    justify-content: center;
    align-items: center;
    margin-bottom: 10px;
    padding: 8px 12px;
    background: rgba(15, 20, 32, 0.55);
    border: 1px solid rgba(148, 163, 184, 0.11);
    border-radius: 16px;
  }
  .studio-select {
    background: var(--surface-2);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 7px 12px;
    font-size: 0.82rem;
    cursor: pointer;
    min-height: 36px;
  }
  .studio-select:hover { border-color: var(--border-strong); }
  .barge-toggle {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(99, 102, 241, 0.15);
    color: #A5B4FC;
    border: 1px solid rgba(129, 140, 248, 0.32);
    border-radius: 10px;
    padding: 6px 11px;
    font-size: 0.80rem;
    font-weight: 500;
    cursor: pointer;
    min-height: 36px;
  }
  .barge-toggle.off {
    background: rgba(255, 255, 255, 0.04);
    color: var(--muted);
    border-color: var(--border);
  }
  .latency-badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    background: rgba(16, 185, 129, 0.12);
    color: #6EE7B7;
    border: 1px solid rgba(16, 185, 129, 0.30);
    border-radius: 999px;
    padding: 5px 11px;
    font-size: 0.77rem;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-variant-numeric: tabular-nums;
  }
  .ctx-label {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 0.82rem;
    color: var(--text-soft);
    cursor: pointer;
    padding: 4px 6px;
  }
  .helper-note {
    display: block;
    color: var(--muted);
    font-size: 0.76rem;
    margin: 2px auto 12px auto;
  }

  .memory-panel {
    display: none;
    max-width: 760px;
    margin: 12px auto 14px auto;
    background: var(--surface);
    border: 1px solid var(--border-strong);
    border-radius: 18px;
    padding: 16px 18px;
    text-align: left;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.35);
  }
  .panel-hdr {
    display: flex;
    align-items: center;
    gap: 8px;
    font-weight: 600;
    font-size: 0.94rem;
    margin-bottom: 10px;
  }
  .mem-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 8px 0;
    border-bottom: 1px solid rgba(148, 163, 184, 0.10);
    font-size: 0.88rem;
    color: var(--text-soft);
  }
  .mem-del { background: transparent; color: #FDA4AF; border: none; cursor: pointer; font-size: 0.85rem; padding: 4px 8px; border-radius: 8px; }
  .mem-del:hover { background: rgba(244, 63, 94, 0.15); }
  .mem-add { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
  .mem-add input, .mem-add select {
    background: #0B0F1A;
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 9px 12px;
    font-size: 0.85rem;
    min-height: 38px;
  }

  .text-bar {
    display: flex;
    gap: 8px;
    max-width: 680px;
    margin: 4px auto 12px auto;
    padding: 5px;
    background: var(--surface-2);
    border: 1px solid var(--border-strong);
    border-radius: 16px;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.25);
  }
  .text-bar input {
    flex: 1;
    background: transparent;
    border: none;
    padding: 10px 14px;
    color: var(--text);
    font-size: 0.93rem;
  }
  .text-bar input::placeholder { color: var(--muted); }
  .text-bar button {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: linear-gradient(135deg, #4F46E5, #6366F1);
    color: #FFFFFF;
    border: none;
    border-radius: 12px;
    padding: 0 18px;
    font-weight: 600;
    font-size: 0.88rem;
    cursor: pointer;
    min-height: 40px;
  }
  .text-bar button:hover { filter: brightness(1.08); }

  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    justify-content: center;
    margin-top: 6px;
  }
  .chip {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    background: rgba(255, 255, 255, 0.04);
    color: var(--text-soft);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 7px 13px;
    font-size: 0.82rem;
    font-weight: 500;
    cursor: pointer;
    min-height: 36px;
    transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
  }
  .chip:hover { background: rgba(99, 102, 241, 0.18); border-color: rgba(129, 140, 248, 0.45); color: #FFFFFF; }
  .chip .ic { color: #818CF8; }

  .chat-feed {
    margin-top: 18px;
    text-align: left;
    max-width: 820px;
    margin-left: auto;
    margin-right: auto;
    max-height: 380px;
    overflow-y: auto;
    padding: 6px 4px;
  }
  .msg-u {
    background: rgba(99, 102, 241, 0.18);
    color: #F8FAFC;
    border: 1px solid rgba(129, 140, 248, 0.30);
    border-radius: 18px 18px 4px 18px;
    padding: 11px 15px;
    margin: 8px 0 6px auto;
    max-width: 84%;
    font-size: 0.93rem;
    line-height: 1.5;
  }
  .msg-b {
    background: var(--surface-2);
    color: var(--text);
    border-radius: 18px 18px 18px 4px;
    padding: 13px 16px;
    margin: 6px auto 10px 0;
    max-width: 92%;
    font-size: 0.95rem;
    line-height: 1.6;
    border: 1px solid var(--border);
  }
  .pill {
    display: inline-block;
    background: rgba(99, 102, 241, 0.16);
    color: #A5B4FC;
    border: 1px solid rgba(129, 140, 248, 0.32);
    border-radius: 999px;
    padding: 2px 9px;
    font-size: 0.74rem;
    margin: 0 5px 6px 0;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  }
  .signout-btn {
    position: fixed;
    top: 14px;
    right: 16px;
    z-index: 20;
    background: var(--surface-2);
    color: var(--text-soft);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 6px 12px;
    font-size: 0.80rem;
    cursor: pointer;
  }
  .signout-btn:hover { border-color: var(--border-strong); color: #fff; }

  @keyframes spin { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
  @keyframes pulse { 0%, 100% { transform: scale(0.95); } 50% { transform: scale(1.07); } }
  @media (prefers-reduced-motion: reduce) {
    .orb-ring { animation: none !important; }
    .btn, .orb-core, .chip { transition: none !important; }
  }
  @media (forced-colors: active) {
    .stage, .btn, .chip, .msg-b, .msg-u, .memory-panel { border: 1px solid ButtonText; }
  }

  /* ======================================================================
     EDGE ASSISTANT PRO — REFERENCE SHELL (DESKTOP + MOBILE, LIGHT & DARK)
     ====================================================================== */
  .app-shell {
    display: flex;
    min-height: 100vh;
    width: 100%;
    background: var(--bg);
    color: var(--text);
  }
  .app-sidebar {
    width: 248px;
    flex-shrink: 0;
    background: #FFFFFF;
    border-right: 1px solid #E5E7EB;
    padding: 18px 14px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }
  body:not(.theme-light) .app-sidebar {
    background: #0E1320;
    border-right-color: rgba(148,163,184,0.14);
  }
  .sb-brand {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 4px 8px 16px 8px;
    font-weight: 700;
    font-size: 1.02rem;
    letter-spacing: -0.02em;
    color: var(--text);
  }
  .sb-group {
    font-size: 0.70rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    color: #94A3B8;
    padding: 14px 10px 6px 10px;
    text-transform: uppercase;
  }
  .sb-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    width: 100%;
    padding: 9px 12px;
    margin-bottom: 3px;
    border-radius: 10px;
    border: 1px solid transparent;
    background: transparent;
    color: var(--text-soft);
    font-size: 0.89rem;
    font-weight: 500;
    cursor: pointer;
    text-decoration: none;
    text-align: left;
  }
  .sb-item-left { display: flex; align-items: center; gap: 10px; }
  .sb-item:hover { background: rgba(37,99,235,0.07); color: #1D4ED8; }
  body:not(.theme-light) .sb-item:hover { background: rgba(59,130,246,0.14); color: #93C5FD; }
  .sb-item.active {
    background: #EFF6FF;
    color: #1D4ED8;
    font-weight: 600;
    border-color: #DBEAFE;
  }
  body:not(.theme-light) .sb-item.active {
    background: rgba(37,99,235,0.22);
    color: #93C5FD;
    border-color: rgba(59,130,246,0.35);
  }
  .sb-badge {
    background: #EFF6FF;
    color: #1D4ED8;
    font-size: 0.74rem;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 999px;
  }
  .sb-footer {
    border-top: 1px solid var(--border);
    padding-top: 12px;
    margin-top: 12px;
  }
  .sb-user {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 10px 2px 10px;
  }
  .avatar-circle {
    width: 32px;
    height: 32px;
    border-radius: 999px;
    background: linear-gradient(135deg, #2563EB, #38BDF8);
    color: #fff;
    font-weight: 700;
    font-size: 0.86rem;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }

  .app-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    padding: 16px 28px 92px 28px;
    max-width: 1180px;
    margin: 0 auto;
    width: 100%;
  }
  .stage {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    border-radius: 0 !important;
    padding: 0 !important;
    text-align: left !important;
    width: 100% !important;
    max-width: 100% !important;
  }
  .ref-topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    margin-bottom: 18px;
  }
  .ref-page-title {
    margin: 0;
    font-size: 1.45rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--text);
  }
  .ref-search {
    display: flex;
    align-items: center;
    gap: 8px;
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 7px 12px;
    width: min(320px, 40vw);
  }
  .ref-search input {
    border: none;
    background: transparent;
    color: var(--text);
    outline: none;
    width: 100%;
    font-size: 0.88rem;
  }
  .ref-kbd {
    font-size: 0.72rem;
    color: var(--muted);
    background: rgba(148,163,184,0.14);
    padding: 2px 6px;
    border-radius: 6px;
    font-family: monospace;
  }
  .ref-top-icons {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .icon-btn {
    position: relative;
    width: 38px;
    height: 38px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--text);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }
  .icon-btn:hover { border-color: #2563EB; color: #2563EB; }
  .notif-dot {
    position: absolute;
    top: 7px;
    right: 8px;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #16A34A;
  }

  /* HERO BANNER (Soft Sky-Blue Gradient + 3D Swirling Orb) */
  .ref-hero {
    position: relative;
    overflow: hidden;
    border-radius: 22px;
    padding: 26px 28px 20px 28px;
    background: linear-gradient(135deg, #EEF5FF 0%, #DFEBFF 50%, #D9E4FF 100%);
    border: 1px solid #DBEAFE;
    margin-bottom: 22px;
  }
  body:not(.theme-light) .ref-hero {
    background: linear-gradient(135deg, #11192E 0%, #162445 55%, #1D2A4E 100%);
    border-color: rgba(59,130,246,0.28);
  }
  .ref-hero-grid {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 20px;
  }
  .ref-hero-left {
    position: relative;
    z-index: 2;
    flex: 1.2;
  }
  .online-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 600;
    background: #DCFCE7;
    color: #15803D;
    margin-bottom: 12px;
  }
  body:not(.theme-light) .online-pill {
    background: rgba(22,163,74,0.20);
    color: #4ADE80;
  }
  .ref-hero-h1 {
    margin: 0 0 6px 0;
    font-size: clamp(1.7rem, 3.2vw, 2.35rem);
    font-weight: 800;
    letter-spacing: -0.03em;
    color: #0F172A;
    line-height: 1.15;
  }
  body:not(.theme-light) .ref-hero-h1 { color: #F8FAFC; }
  .ref-hero-sub {
    margin: 0 0 18px 0;
    font-size: 1.08rem;
    color: #334155;
    font-weight: 500;
  }
  body:not(.theme-light) .ref-hero-sub { color: #CBD5E1; }
  .ref-hero-btns {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 12px;
  }
  .btn-live-call {
    background: #1D4ED8 !important;
    color: #FFFFFF !important;
    border: none !important;
    border-radius: 12px !important;
    padding: 11px 20px !important;
    font-weight: 600 !important;
    box-shadow: 0 6px 18px rgba(29,78,216,0.32) !important;
  }
  .btn-start {
    background: #FFFFFF !important;
    color: #0F172A !important;
    border: 1px solid #CBD5E1 !important;
    border-radius: 12px !important;
    padding: 11px 20px !important;
    font-weight: 600 !important;
    box-shadow: 0 2px 8px rgba(15,23,42,0.05) !important;
  }
  body:not(.theme-light) .btn-start {
    background: rgba(15,23,42,0.65) !important;
    color: #F8FAFC !important;
    border-color: rgba(148,163,184,0.28) !important;
  }
  .ref-hero-orb-col {
    position: relative;
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
  }
  .ref-orb-wrap {
    position: relative;
    width: 196px;
    height: 196px;
    border: none;
    background: transparent;
    cursor: pointer;
    padding: 0;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .ref-orb-svg {
    width: 196px;
    height: 196px;
    filter: drop-shadow(0 14px 28px rgba(37,99,235,0.32));
    animation: spinSlow 24s linear infinite;
  }
  @keyframes spinSlow { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
  .ref-voice-bar {
    position: relative;
    z-index: 2;
    margin-top: 14px;
    background: rgba(255,255,255,0.88);
    backdrop-filter: blur(10px);
    border: 1px solid rgba(15,23,42,0.09);
    border-radius: 14px;
    padding: 6px 12px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
  }
  body:not(.theme-light) .ref-voice-bar {
    background: rgba(15,23,42,0.72);
    border-color: rgba(148,163,184,0.20);
  }
  .ref-voice-bar select, .ref-voice-bar .barge-toggle {
    background: transparent !important;
    border: none !important;
    border-radius: 8px !important;
    padding: 6px 10px !important;
    font-size: 0.85rem !important;
    color: var(--text) !important;
    min-height: 34px !important;
  }
  .ref-vsep { width: 1px; height: 22px; background: var(--border); }

  /* Quick Actions 4-Card Row */
  .ref-sec-hdr {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin: 18px 0 10px 0;
  }
  .ref-sec-title {
    margin: 0;
    font-size: 1.02rem;
    font-weight: 700;
    color: var(--text);
  }
  .ref-view-all {
    font-size: 0.84rem;
    font-weight: 600;
    color: #2563EB;
    text-decoration: none;
  }
  .qa-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    margin-bottom: 18px;
  }
  .qa-card {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 14px 16px;
    border-radius: 14px;
    background: var(--surface-2);
    border: 1px solid var(--border);
    color: var(--text);
    font-size: 0.90rem;
    font-weight: 600;
    cursor: pointer;
    transition: border-color 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease;
  }
  .qa-card:hover {
    border-color: #2563EB;
    transform: translateY(-1px);
    box-shadow: 0 6px 18px rgba(37,99,235,0.10);
  }
  .qa-card svg { color: #2563EB; }

  /* Recent Videos 3-Column Card Grid */
  .rv-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 14px;
    margin-bottom: 18px;
  }
  .rv-card {
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 14px;
    overflow: hidden;
    transition: transform 0.15s ease, border-color 0.15s ease;
  }
  .rv-card:hover { transform: translateY(-2px); border-color: #2563EB; }
  .rv-thumb {
    position: relative;
    width: 100%;
    aspect-ratio: 16 / 9;
    background: #0F172A;
    overflow: hidden;
  }
  .rv-thumb video {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
    border-radius: 0;
  }
  .rv-dur {
    position: absolute;
    right: 8px;
    bottom: 8px;
    background: rgba(15,23,42,0.82);
    color: #fff;
    font-size: 0.72rem;
    font-weight: 600;
    padding: 2px 7px;
    border-radius: 6px;
  }
  .rv-title {
    padding: 10px 12px;
    font-size: 0.88rem;
    font-weight: 600;
    color: var(--text);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* Bottom Floating Composer Bar */
  .ref-composer {
    position: fixed;
    bottom: 16px;
    left: 276px;
    right: 28px;
    max-width: 1124px;
    margin: 0 auto;
    display: flex;
    align-items: center;
    gap: 8px;
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 6px 8px;
    box-shadow: 0 10px 30px rgba(15,23,42,0.10);
    z-index: 40;
  }
  .ref-composer input {
    flex: 1;
    border: none;
    background: transparent;
    color: var(--text);
    font-size: 0.94rem;
    padding: 8px 6px;
    outline: none;
  }
  .comp-plus, .comp-mic {
    width: 38px;
    height: 38px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: transparent;
    color: var(--text-soft);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }
  .comp-send {
    width: 38px;
    height: 38px;
    border-radius: 10px;
    border: none;
    background: #1D4ED8;
    color: #fff;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }

  /* High-Contrast Professional Drafts & Text Box System (Light + Dark) */
  .panel-hdr-pro {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    font-weight: 700;
    font-size: 0.98rem;
    color: #1D4ED8;
    margin-bottom: 12px;
  }
  body:not(.theme-light) .panel-hdr-pro { color: #93C5FD; }
  .draft-item {
    cursor: pointer;
    padding: 11px 12px;
    margin-bottom: 8px;
    border-radius: 12px;
    background: var(--surface-2);
    border: 1px solid var(--border);
    transition: border-color 0.15s ease, background 0.15s ease, box-shadow 0.15s ease;
  }
  .draft-item:hover {
    border-color: #3B82F6;
    box-shadow: 0 3px 10px rgba(37, 99, 235, 0.08);
  }
  .draft-item.active {
    background: #EFF6FF;
    border: 1.5px solid #2563EB;
    box-shadow: 0 4px 12px rgba(37, 99, 235, 0.12);
  }
  body:not(.theme-light) .draft-item.active {
    background: rgba(37, 99, 235, 0.22);
    border-color: #60A5FA;
  }
  .draft-title {
    font-size: 0.88rem;
    font-weight: 700;
    color: var(--text);
    margin-bottom: 4px;
    line-height: 1.35;
  }
  .draft-item.active .draft-title { color: #1E3A8A; }
  body:not(.theme-light) .draft-item.active .draft-title { color: #F8FAFC; }
  .draft-meta {
    font-size: 0.74rem;
    color: var(--muted);
    display: flex;
    justify-content: space-between;
    gap: 6px;
  }
  .draft-file-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 8px;
    background: #EFF6FF;
    color: #1D4ED8;
    font-size: 0.76rem;
    font-weight: 600;
    font-family: monospace;
  }
  body:not(.theme-light) .draft-file-pill {
    background: rgba(37, 99, 235, 0.20);
    color: #93C5FD;
  }
  .pro-field-label {
    display: block;
    font-size: 0.76rem;
    font-weight: 700;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.04em;
    margin: 10px 0 5px 2px;
  }
  .pro-input, .pro-textarea, .mem-add input, .mem-add select {
    width: 100%;
    background: #F8FAFC !important;
    color: #0F172A !important;
    border: 1.5px solid #CBD5E1 !important;
    border-radius: 12px !important;
    padding: 11px 14px !important;
    font-size: 0.91rem !important;
    line-height: 1.6 !important;
    outline: none !important;
    transition: border-color 0.15s ease, box-shadow 0.15s ease, background 0.15s ease !important;
  }
  .pro-input:focus, .pro-textarea:focus, .mem-add input:focus, .mem-add select:focus {
    background: #FFFFFF !important;
    border-color: #2563EB !important;
    box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.16) !important;
  }
  body:not(.theme-light) .pro-input,
  body:not(.theme-light) .pro-textarea,
  body:not(.theme-light) .mem-add input,
  body:not(.theme-light) .mem-add select {
    background: #0F172A !important;
    color: #F8FAFC !important;
    border-color: rgba(148, 163, 184, 0.28) !important;
  }
  body:not(.theme-light) .pro-input:focus,
  body:not(.theme-light) .pro-textarea:focus {
    background: #111C33 !important;
    border-color: #60A5FA !important;
    box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.22) !important;
  }
  .pro-save-btn {
    background: #1D4ED8 !important;
    color: #FFFFFF !important;
    border: none !important;
    font-weight: 600 !important;
  }
  .pro-danger-btn {
    background: #FEF2F2 !important;
    color: #DC2626 !important;
    border: 1px solid #FECACA !important;
    font-weight: 600 !important;
  }
  body:not(.theme-light) .pro-danger-btn {
    background: rgba(220, 38, 38, 0.16) !important;
    color: #FCA5A5 !important;
    border-color: rgba(248, 113, 113, 0.35) !important;
  }

  /* Mobile Bottom Nav & Responsive Breakpoint */
  .mobile-topbar, .mobile-bottom-nav { display: none; }
  @media (max-width: 900px) {
    .app-sidebar { display: none; }
    .app-main { padding: 12px 14px 136px 14px; }
    .ref-topbar { display: none; }
    .mobile-topbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 4px 2px 12px 2px;
    }
    .ref-hero-grid { flex-direction: column-reverse; text-align: center; }
    .ref-hero-btns { justify-content: center; }
    .ref-hero-btns .btn { width: 100%; justify-content: center; }
    .ref-orb-wrap, .ref-orb-svg { width: 150px; height: 150px; }
    .qa-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .rv-grid { grid-template-columns: 1fr; }
    .ref-composer { left: 12px; right: 12px; bottom: 68px; }
    .mobile-bottom-nav {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      position: fixed;
      left: 0;
      right: 0;
      bottom: 0;
      background: var(--surface-2);
      border-top: 1px solid var(--border);
      padding: 8px 6px calc(8px + env(safe-area-inset-bottom));
      z-index: 45;
    }
    .mb-tab {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 3px;
      font-size: 0.72rem;
      font-weight: 600;
      color: var(--muted);
      background: transparent;
      border: none;
      text-decoration: none;
      cursor: pointer;
    }
    .mb-tab.active { color: #1D4ED8; }
  }
""" + Path(__file__).with_name("assistant.css").read_text(encoding="utf-8") + """
</style>
</head>
<body class="theme-light" data-dashboard='""" + escape(os.getenv("DASHBOARD_URL","")) + """'>
<div class="app-shell">
  <!-- LEFT SIDEBAR (Matches Reference Mockup) -->
  <aside class="app-sidebar">
    <div>
      <div class="sb-brand">
        <svg width="28" height="28" viewBox="0 0 36 36" fill="none">
          <path d="M9 9.5L26.5 4.5L23.5 11.5L13 14.5L9 9.5Z" fill="#2563EB"/>
          <path d="M7.5 18L24.5 13.5L21.5 20.5L11.5 23.2L7.5 18Z" fill="#3B82F6"/>
          <path d="M9.5 26.8L26 22.5L23 29.5L12.5 32L9.5 26.8Z" fill="#1D4ED8"/>
        </svg>
        <span>Edge Assistant Pro</span>
      </div>

      <button class="sb-item active" onclick="window.scrollTo({top:0,behavior:'smooth'})">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/></svg> Assistant</span>
      </button>
      <button id="draftsToggleBtn" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg> Drafts</span>
        <span id="draftsCountBadge" class="sb-badge"></span>
      </button>
      <a data-page="bookings" target="_blank" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/></svg> Bookings</span>
      </a>
      <button id="memToggleBtn" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg> Knowledge</span>
      </button>

      <div class="sb-group">Studio</div>
      <a data-page="studio" target="_blank" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="16" rx="2"/><polygon points="10 9 15 12 10 15 10 9"/></svg> Video Studio</span>
      </a>
      <a data-page="video_folder" target="_blank" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><rect x="2" y="2" width="20" height="20" rx="2.18"/><line x1="7" y1="2" x2="7" y2="22"/><line x1="17" y1="2" x2="17" y2="22"/></svg> Video Library</span>
      </a>
      <a data-page="calendar" target="_blank" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="3" y1="10" x2="21" y2="10"/></svg> Calendar</span>
      </a>
      <a data-page="clone" target="_blank" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/></svg> Voice Clone</span>
      </a>

      <div class="sb-group">Insights</div>
      <a data-page="intelligence" target="_blank" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><polyline points="23 6 13.5 15.5 8.5 10.5 1 18"/></svg> YouTube Research</span>
      </a>
      <a data-page="analytics" target="_blank" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg> Analytics</span>
      </a>
      <a data-page="finance" target="_blank" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"/></svg> Finance</span>
      </a>
    </div>

    <div class="sb-footer">
      <a data-page="settings" target="_blank" class="sb-item">
        <span class="sb-item-left"><svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4"/></svg> Settings</span>
      </a>
      <div class="sb-user">
        <span class="avatar-circle">M</span>
        <span style="font-size:0.90rem;font-weight:600;color:var(--text);">Mizan</span>
      </div>
    </div>
  </aside>

  <!-- MAIN CONTENT AREA -->
  <div class="app-main">
    <main id="stage" class="stage">
      <!-- Mobile Header -->
      <div class="mobile-topbar">
        <button id="mobileMenu" class="icon-btn" aria-label="Menu"><svg class="ic" viewBox="0 0 24 24"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></svg></button>
        <div class="sb-brand" style="padding:0;">
          <svg width="24" height="24" viewBox="0 0 36 36" fill="none">
            <path d="M9 9.5L26.5 4.5L23.5 11.5L13 14.5L9 9.5Z" fill="#2563EB"/>
            <path d="M7.5 18L24.5 13.5L21.5 20.5L11.5 23.2L7.5 18Z" fill="#3B82F6"/>
            <path d="M9.5 26.8L26 22.5L23 29.5L12.5 32L9.5 26.8Z" fill="#1D4ED8"/>
          </svg>
          <span>Edge Assistant Pro</span>
        </div>
        <div class="ref-top-icons">
          <button class="icon-btn" onclick="document.getElementById('themeToggleBtn').click()" id="mobileTheme" title="Theme">🌙</button>
          <span class="avatar-circle" style="width:30px;height:30px;font-size:0.8rem;">M</span>
        </div>
      </div>

      <!-- Desktop Top Header -->
      <header class="ref-topbar">
        <h2 class="ref-page-title">Assistant</h2>
        <div class="ref-search">
          <svg class="ic ic-sm" viewBox="0 0 24 24" style="color:var(--muted);"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
          <input id="topSearchInput" type="text" placeholder="Search pages" aria-label="Search pages" />
          <div id="menuResults"></div>
          <span class="ref-kbd">⌘K</span>
        </div>
        <div class="ref-top-icons">
          <span id="liveTimer" class="latency-badge" style="display:none;">00:00</span>
          <span id="latencyBadge" class="latency-badge" style="display:none;">Ready</span>
          <button id="pwaInstallBtn" class="barge-toggle" style="display:none;">অ্যাপ ইনস্টল</button>
          <button id="themeToggleBtn" class="icon-btn" title="Light / Dark Mode পরিবর্তন করুন">🌙</button>
          <button id="remToggleBtn" class="icon-btn" title="রিমাইন্ডার ও অ্যালার্ট">
            <svg class="ic" viewBox="0 0 24 24"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
            <span class="notif-dot"></span>
            <span id="remCountBadge" style="display:none;"></span>
          </button>
          <span class="avatar-circle">M</span>
        </div>
      </header>

      <!-- HERO BANNER (Matches Reference Gradient + 3D Swirling Blue Orb) -->
      <section class="ref-hero">
        <div class="ref-hero-grid">
          <div class="ref-hero-left">
            <div id="connection" class="online-pill" role="status" data-state="checking">Connecting…</div>
            <h1 class="ref-hero-h1">Live Bangla AI</h1>
            <div id="status" class="ref-hero-sub">কীভাবে সাহায্য করতে পারি?</div>

            <div class="ref-hero-btns">
              <button id="liveCallBtn" class="btn btn-live-call">
                <svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/></svg>
                <span>Start live call</span>
              </button>
              <button id="startBtn" class="btn btn-start">
                <svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg>
                <span>Hands-free</span>
              </button>
              <button id="sendNowBtn" class="btn btn-send"><span>পাঠাও</span></button>
              <button id="muteMicBtn" class="btn btn-secondary" style="display:none;"><span>🔇 Mute Mic</span></button>
              <button id="interruptBtn" class="btn btn-interrupt"><span>থামিয়ে বলুন</span></button>
              <button id="stopBtn" class="btn btn-stop"><span>থামাও</span></button>
            </div>
          </div>

          <div class="ref-hero-orb-col">
            <button id="orbBtn" class="ref-orb-wrap" aria-label="Start or Stop Hands-Free Live Talk">
              <div class="orb-core">""" + _voice_orb() + """</div>
            </button>
            <div class="wave-wrap" style="margin:2px auto 0 auto;height:28px;width:190px;"><canvas id="waveCanvas" width="220" height="28"></canvas></div>
          </div>
        </div>

        <!-- Floating Voice Settings Bar -->
        <div class="ref-voice-bar">
          <select id="voiceSelect" aria-label="Select Voice">
            <option value="bn-BD-NabanitaNeural" selected>Nabanita Pro</option>
            <option value="bn-BD-PradeepNeural">Pradeep Pro</option>
            <option value="gemini:Fola">Gemini Live · Fola</option>
            <option value="gemini:Aoede">Gemini Studio · Aoede</option>
            <option value="gemini:Charon">Gemini Studio · Charon</option>
          </select>
          <span class="ref-vsep"></span>
          <select id="rateSelect" aria-label="Language & Speed">
            <option value="+4%" selected>Bangla · Studio</option>
            <option value="+0%">Bangla · Calm</option>
            <option value="+10%">Bangla · Fast</option>
          </select>
          <span class="ref-vsep"></span>
          <button id="voiceSettings" class="barge-toggle" aria-expanded="false" aria-controls="voiceExtra">☷ Voice settings</button>
        </div>
        <div id="voiceExtra" hidden class="voice-extra">
          <label class="ctx-label">কণ্ঠ শনাক্তকরণ
            <select id="speechMode" aria-label="কণ্ঠ শনাক্তকরণ">
              <option value="auto">স্বাভাবিক</option>
              <option value="local">বাংলা Whisper · সার্ভারে</option>
              <option value="guest">অতিথির প্রশ্ন · একবার</option>
            </select>
          </label>
          <label class="ctx-label"><input type="checkbox" id="cleanVoice"> অতিরিক্ত শব্দ কমান</label>
          <label class="ctx-label"><input type="checkbox" id="singleTurn"> একবার বলে থামুন</label>
          <small>Whisper-এ শুধু লেখা AI সেবায় যেতে পারে। অতিথির প্রশ্নে শুধু সময়, তারিখ ও সাহায্য।</small>
          <button id="bargeToggleBtn" class="barge-toggle off">⚡ Barge-In: OFF</button>
          <button id="execToggleBtn">Posts &amp; proposals</button>
          <button onclick="document.getElementById('memToggleBtn').click()">Memory</button>
          <button id="wakeBtn" class="barge-toggle" aria-pressed="false">এই এজ · Wake Word</button>
          <label class="ctx-label" style="margin-left:auto;"><input type="checkbox" id="textOnly"> Text only</label>
          <label><input type="checkbox" disabled id="contextToggle"> Remember history</label>
          <button id="clearContext">Clear history</button>
        </div>
      </section>

      <div id="approvals" aria-live="polite"></div>

      <!-- QUICK ACTIONS (Exact 4-Card Row) -->
      <div class="ref-sec-hdr"><h3 class="ref-sec-title">Quick actions</h3></div>
      <div class="qa-grid">
        <a data-page="studio" class="qa-card">
          <svg class="ic" viewBox="0 0 24 24"><rect x="2" y="5" width="15" height="14" rx="2"/><polygon points="23 7 17 12 23 17 23 7"/></svg>
          <span>New video</span>
        </a>
        <button id="briefingBtn" class="qa-card">
          <svg class="ic" viewBox="0 0 24 24"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>
          <span>Daily briefing</span>
        </button>
        <button class="qa-card" onclick="document.getElementById('remToggleBtn').click()">
          <svg class="ic" viewBox="0 0 24 24"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
          <span>Add reminder</span>
        </button>
        <button class="qa-card" onclick="document.getElementById('draftsToggleBtn').click()">
          <svg class="ic" viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
          <span>Open drafts</span>
        </button>
      </div>
      <input id="visionInput" type="file" accept="image/*" style="display:none;" />
      <button id="visionBtn" style="display:none;"></button>

      <!-- RECENT VIDEOS (3-Column Real Video Cards) -->
      <div class="ref-sec-hdr">
        <h3 class="ref-sec-title">Recent videos</h3>
        <a data-page="video_folder" target="_blank" class="ref-view-all">View all →</a>
      </div>
      <div id="recentVideosGrid" class="rv-grid">
        <div class="rv-card"><div class="rv-title" style="color:var(--muted);">Loading recent videos...</div></div>
      </div>

  <div style="display:flex;gap:8px;flex-wrap:wrap;margin:12px 0" role="group" aria-label="কাজ ও হিসাব">
    <button class="chip" onclick="sendText('এখন কী করব?')">এখন কী করব?</button>
    <button class="chip" onclick="sendText('আগামীকালের বুকিং দেখাও')">আগামীকালের বুকিং</button>
    <button class="chip" onclick="sendText('আজ আর গতকালের হিসাব তুলনা করো')">দুই দিনের হিসাব</button>
  </div>
  <div id="proactiveAlerts" aria-live="polite"></div>
  <div id="reminderPanel" class="memory-panel">
    <div class="panel-hdr" style="color:#34D399;">
      <svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2 2"/></svg>
      <span>স্মার্ট রিমাইন্ডার ও প্রো-অ্যাক্টিভ অ্যালার্ট</span>
    </div>
    <div id="remList">লোড হচ্ছে...</div>
    <div class="mem-add">
      <input id="remTitle" type="text" placeholder="কাজের বিবরণ (যেমন: ক্লায়েন্টের ওয়েডিং অ্যালবাম ডেলিভারি)" style="flex:2;min-width:180px;" />
      <input id="remDue" type="datetime-local" style="flex:1;min-width:165px;" />
      <select id="remCat">
        <option value="photo_studio">ফটো স্টুডিও</option>
        <option value="client">ক্লায়েন্ট</option>
        <option value="video">ভিডিও/রিলস</option>
        <option value="work">ব্যবসা/কাজ</option>
        <option value="personal">ব্যক্তিগত</option>
      </select>
      <select id="remPrio">
        <option value="high">জরুরি</option>
        <option value="normal" selected>সাধারণ</option>
      </select>
      <button id="remSaveBtn" class="btn" style="background:#059669;color:#fff;padding:8px 16px;min-height:38px;">সেট করুন</button>
    </div>
  </div>

  <div id="execPanel" class="memory-panel">
    <div class="panel-hdr" style="color:#C084FC;">
      <svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
      <span>এক্সিকিউটিভ অ্যাকশন (ফেসবুক পোস্ট ও ক্লায়েন্ট প্রপোজাল)</span>
    </div>
    <div class="mem-add" style="margin-bottom:10px;">
      <select id="execType">
        <option value="fb_post">ফেসবুক অফার পোস্ট</option>
        <option value="proposal">ক্লায়েন্ট কোটেশন / প্রপোজাল</option>
      </select>
      <input id="execTopic" type="text" placeholder="বিষয় / ক্লায়েন্টের নাম (যেমন: ঈদ ওয়েডিং প্যাকেজ / রাফি সাহেব)" style="flex:1.4;min-width:170px;" />
      <input id="execDetail" type="text" placeholder="অফার / সার্ভিস / বাজেট (যেমন: ২০% ডিসকাউন্ট, ২৫ হাজার টাকা)" style="flex:1.4;min-width:170px;" />
      <button id="execRunBtn" class="btn" style="background:linear-gradient(135deg,#7C3AED,#4F46E5);color:#fff;padding:8px 16px;min-height:38px;">তৈরি করুন</button>
    </div>
    <div id="execList">লোড হচ্ছে...</div>
  </div>

  <div id="draftsPanel" class="memory-panel" style="max-width:100%;">
    <div class="panel-hdr-pro">
      <span style="display:flex;align-items:center;gap:8px;">
        <svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
        <span>এজেন্ট ড্রাফট ফোল্ডার (রিয়েল-টাইম ডিটেইলস)</span>
      </span>
      <span id="draftsDirLabel" class="draft-file-pill">drafts/</span>
    </div>
    <div class="mem-add" style="margin-bottom:12px;">
      <select id="draftsFilter" style="width:auto;min-width:150px;">
        <option value="all">সব ড্রাফট</option>
        <option value="facebook_post">ফেসবুক পোস্ট</option>
        <option value="client_proposal">ক্লায়েন্ট প্রপোজাল</option>
      </select>
      <input id="draftsSearch" type="text" placeholder="🔍 ড্রাফট খুঁজুন..." style="flex:1.5;min-width:180px;" />
      <button id="draftsRefreshBtn" class="btn pro-save-btn" style="padding:8px 16px;min-height:42px;width:auto;">🔄 রিফ্রেশ</button>
    </div>
    <div style="display:grid;grid-template-columns:minmax(240px,1fr) minmax(300px,1.65fr);gap:14px;align-items:start;">
      <div id="draftsFolderList" style="max-height:400px;overflow-y:auto;background:var(--surface-2);border:1px solid var(--border);border-radius:14px;padding:10px;">লোড হচ্ছে...</div>
      <div id="draftDetailBox" style="background:var(--surface-2);border:1px solid var(--border);border-radius:14px;padding:16px;min-height:260px;">
        <div style="color:var(--muted);font-size:0.88rem;">বাম পাশের ফোল্ডার লিস্ট থেকে যেকোনো একটি ড্রাফটে ক্লিক করলে এখানে তার সম্পূর্ণ ডিটেইলস রিয়েল-টাইমে দেখাবে।</div>
      </div>
    </div>
  </div>

  <div id="memoryPanel" class="memory-panel">
    <div class="panel-hdr" style="color:#818CF8;">
      <svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z"/><path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z"/></svg>
      <span>ব্যক্তিগত ও ব্যবসার স্থায়ী মেমোরি</span>
    </div>
    <p>সেভ করা তথ্য অনলাইন AI-এর কাছে যেতে পারে। পাসওয়ার্ড, PIN বা গোপন তথ্য দেবেন না। একই বিষয় সেভ করলে আগের মান বদলাবে।</p>
    <div id="memList">লোড হচ্ছে...</div>
    <div class="mem-add">
      <select id="memCat">
        <option value="photo_studio">ফটো স্টুডিও</option>
        <option value="business">ব্যবসা</option>
        <option value="personal">ব্যক্তিগত</option>
      </select>
      <input id="memKey" type="text" placeholder="বিষয় (যেমন: স্টুডিওর নাম / ওয়েডিং রেট)" style="flex:1;min-width:140px;" />
      <input id="memVal" type="text" placeholder="বিস্তারিত (যেমন: ড্রীম স্টুডিও, ঢাকা / ২৫,০০০ টাকা)" style="flex:1.5;min-width:180px;" />
      <button id="memSaveBtn" class="btn" style="background:#4F46E5;color:#fff;padding:8px 16px;min-height:38px;">সেভ করুন</button>
    </div>
  </div>

  <div id="feed" class="chat-feed"></div>

      <!-- BOTTOM FLOATING COMPOSER BAR (Matches Reference Mockup) -->
      <div class="ref-composer">
        <button class="comp-plus" onclick="document.getElementById('visionBtn').click()" title="ছবি বা ডকুমেন্ট আপলোড">+</button>
        <input id="textInput" type="text" aria-label="Message Edge Assistant" placeholder="Ask Edge anything..." />
        <button class="comp-mic" onclick="document.getElementById('startBtn').click()" title="ভয়েস">
          <svg class="ic" viewBox="0 0 24 24"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/></svg>
        </button>
        <button id="textSendBtn" class="comp-send" aria-label="Send message">
          <svg class="ic" viewBox="0 0 24 24"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>
        </button>
      </div>
    </main>
  </div>
</div>

<!-- MOBILE BOTTOM NAV (Matches Phone Mockup) -->
<nav class="mobile-bottom-nav">
  <button class="mb-tab active" onclick="window.scrollTo({top:0,behavior:'smooth'})">
    <svg class="ic" viewBox="0 0 24 24"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/></svg>
    <span>Assistant</span>
  </button>
  <a data-page="studio" class="mb-tab">
    <svg class="ic" viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="16" rx="2"/><polygon points="10 9 15 12 10 15 10 9"/></svg>
    <span>Studio</span>
  </a>
  <a data-page="video_folder" class="mb-tab">
    <svg class="ic" viewBox="0 0 24 24"><rect x="2" y="2" width="20" height="20" rx="2.18"/><line x1="7" y1="2" x2="7" y2="22"/><line x1="17" y1="2" x2="17" y2="22"/></svg>
    <span>Library</span>
  </a>
  <button class="mb-tab" id="moreMenu">
    <svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/></svg>
    <span>More</span>
  </button>
</nav>

<script>
const API_BASE = "__API_BASE__";
const sessionToken = "__EDGE_TOKEN__";
async function edgeFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("X-Edge-UI", "1");
  if (sessionToken) headers.set("Authorization", "Bearer " + sessionToken);
  const response = await fetch(url, {...options, headers});
  if (options.method==="DELETE" && !response.ok) {
    const reason = await response.clone().json().catch(()=>({}));
    appendBubble("bot",reason.detail || "মুছে ফেলা যায়নি।");
  }
  if (response.status === 401 && !sessionToken) location.reload();
  return response;
}
if (!sessionToken) {
  const logout = document.createElement("button");
  logout.className = "signout-btn";
  logout.textContent = "Sign out";
  logout.onclick = async () => {
    await edgeFetch("/auth/logout", {method:"POST",redirect:"manual"});
    location.replace("/live");
  };
  document.querySelector(".sb-footer").append(logout);
}
const stage = document.getElementById("stage");
const statusEl = document.getElementById("status");
const waveCanvas = document.getElementById("waveCanvas");
const waveCtx = waveCanvas.getContext("2d");
const orbCore = document.querySelector(".orb-core");
const startBtn = document.getElementById("startBtn");
const sendNowBtn = document.getElementById("sendNowBtn");
const muteMicBtn = document.getElementById("muteMicBtn");
const interruptBtn = document.getElementById("interruptBtn");
const stopBtn = document.getElementById("stopBtn");
const bargeToggleBtn = document.getElementById("bargeToggleBtn");
const liveTimerEl = document.getElementById("liveTimer");
const orbBtn = document.getElementById("orbBtn");
const textInput = document.getElementById("textInput");
const textSendBtn = document.getElementById("textSendBtn");
const feedEl = document.getElementById("feed");
const voiceSelect = document.getElementById("voiceSelect");
const rateSelect = document.getElementById("rateSelect");
const latencyBadge = document.getElementById("latencyBadge");
const visionBtn = document.getElementById("visionBtn");
const visionInput = document.getElementById("visionInput");
const memToggleBtn = document.getElementById("memToggleBtn");
const memoryPanel = document.getElementById("memoryPanel");
const memList = document.getElementById("memList");
const memCat = document.getElementById("memCat");
const memKey = document.getElementById("memKey");
const memVal = document.getElementById("memVal");
const memSaveBtn = document.getElementById("memSaveBtn");
const briefingBtn = document.getElementById("briefingBtn");
const remToggleBtn = document.getElementById("remToggleBtn");
const remCountBadge = document.getElementById("remCountBadge");
const reminderPanel = document.getElementById("reminderPanel");
const remList = document.getElementById("remList");
const remTitle = document.getElementById("remTitle");
const remDue = document.getElementById("remDue");
const remCat = document.getElementById("remCat");
const remPrio = document.getElementById("remPrio");
const remSaveBtn = document.getElementById("remSaveBtn");
const execToggleBtn = document.getElementById("execToggleBtn");
const execPanel = document.getElementById("execPanel");
const execType = document.getElementById("execType");
const execTopic = document.getElementById("execTopic");
const execDetail = document.getElementById("execDetail");
const execRunBtn = document.getElementById("execRunBtn");
const execList = document.getElementById("execList");
const draftsToggleBtn = document.getElementById("draftsToggleBtn");
const draftsCountBadge = document.getElementById("draftsCountBadge");
const draftsPanel = document.getElementById("draftsPanel");
const draftsDirLabel = document.getElementById("draftsDirLabel");
const draftsFilter = document.getElementById("draftsFilter");
const draftsSearch = document.getElementById("draftsSearch");
const draftsRefreshBtn = document.getElementById("draftsRefreshBtn");
const draftsFolderList = document.getElementById("draftsFolderList");
const draftDetailBox = document.getElementById("draftDetailBox");

let sessionId = "edge_live_" + Math.random().toString(36).slice(2, 9);
const speechMode = document.getElementById("speechMode");
const cleanVoice = document.getElementById("cleanVoice");
const singleTurn = document.getElementById("singleTurn");
function resumeConversation(delay) {
  if (!liveMode) return;
  if (singleTurn.checked || speechMode.value === "guest") return stopLiveMode();
  const ticket = micEpoch;
  setTimeout(()=>{if(ticket === micEpoch) beginListeningTurn();},delay);
}
let liveMode = false;
let isBusy = false;
let micStream = null, filteredMic = null, ambientRms = .004;
let audioCtx = null;
let analyser = null;
let outAnalyser = null;
let vadTimer = null;
let bargeTimer = null;
let bargeInEnabled = false;
let bargeLoudFrames = 0;
let liveStartMs = 0;
let liveClockTimer = null;
let currentMode = "";
let mediaRecorder = null;
let audioChunks = [];
let speechDetected = false;
let speechStartMs = 0;
let lastLoudMs = 0;
let currentAudio = null;
let currentBufferSource = null;
let loudFrames = 0;
let audioQueue = [];
let isPlayingQueue = false;
let streamFinished = true;
let activeAbort = null;
let lastActivityMs = Date.now();
let liveWatchdogTimer = null;
let micMuted = false;
let _hfMediaDest = null;
let _hfBgAudioEl = null;
let _hfSilentOsc = null;

// --- 60fps Audio-Reactive Gemini Live Waveform & Orb Pulse ---
let wavePhase = 0;
function renderWaveformLoop() {
  const w = waveCanvas.width;
  const h = waveCanvas.height;
  waveCtx.clearRect(0, 0, w, h);
  wavePhase += 0.08;

  const bars = 28;
  const gap = 5;
  const barW = (w - gap * (bars - 1)) / bars;
  let freqData = null;

  if (currentMode === "speaking" && outAnalyser) {
    freqData = new Uint8Array(outAnalyser.frequencyBinCount);
    outAnalyser.getByteFrequencyData(freqData);
  } else if ((currentMode === "listening" || currentMode === "recording") && analyser) {
    freqData = new Uint8Array(analyser.frequencyBinCount);
    analyser.getByteFrequencyData(freqData);
  }

  let avgEnergy = 0;
  for (let i = 0; i < bars; i++) {
    const mirrorIdx = Math.abs(i - (bars - 1) / 2);
    let norm = 0.08;

    if (freqData) {
      const bin = Math.min(freqData.length - 1, Math.floor((mirrorIdx / (bars / 2)) * 28) + 2);
      norm = Math.max(0.08, (freqData[bin] || 0) / 225);
    } else if (currentMode === "thinking") {
      norm = 0.16 + 0.34 * Math.abs(Math.sin(wavePhase * 1.4 - i * 0.28));
    } else {
      norm = 0.07 + 0.06 * Math.sin(wavePhase * 0.6 + i * 0.35);
    }

    avgEnergy += norm;
    const barH = Math.max(4, Math.min(h - 4, norm * (h - 4)));
    const x = i * (barW + gap);
    const y = (h - barH) / 2;

    const grad = waveCtx.createLinearGradient(0, y, 0, y + barH);
    if (currentMode === "recording") {
      grad.addColorStop(0, "#EA4335");
      grad.addColorStop(1, "#FBBC05");
    } else if (currentMode === "speaking") {
      grad.addColorStop(0, "#34A853");
      grad.addColorStop(1, "#24C1E0");
    } else if (currentMode === "thinking") {
      grad.addColorStop(0, "#FBBC05");
      grad.addColorStop(1, "#9B72CB");
    } else {
      grad.addColorStop(0, "#8AB4F8");
      grad.addColorStop(1, "#9B72CB");
    }

    waveCtx.fillStyle = grad;
    waveCtx.beginPath();
    waveCtx.roundRect(x, y, barW, barH, barW / 2);
    waveCtx.fill();
  }

  if (orbCore) {
    const energy = avgEnergy / bars;
    const scale = 1 + Math.min(0.14, energy * 0.18);
    orbCore.style.transform = `scale(${scale.toFixed(3)})`;
  }
  requestAnimationFrame(renderWaveformLoop);
}
requestAnimationFrame(renderWaveformLoop);

function discardRecorder() {
  clearInterval(vadTimer);
  sendNowBtn.style.display = "none";
  if (mediaRecorder) {
    mediaRecorder.onstop = null;
    mediaRecorder.ondataavailable = null;
    if (mediaRecorder.state==="recording") mediaRecorder.stop();
    mediaRecorder = null;
  }
  audioChunks = [];
  speechDetected = false;
}

function stopPlayback() {
  playbackEpoch++;
  window.speechSynthesis?.cancel();
  audioQueue = [];
  isPlayingQueue = false;
  streamFinished = true;
  clearInterval(bargeTimer);
  interruptBtn.style.display = "none";
  if (activeAbort) {
    try { activeAbort.abort(); } catch (e) {}
    activeAbort = null;
  }
  if (currentBufferSource) {
    try { currentBufferSource.stop(); } catch (e) {}
    currentBufferSource = null;
  }
  if (currentAudio) {
    try { currentAudio.pause(); } catch (e) {}
    currentAudio = null;
  }
}

async function ensureAudioContextUnlocked() {
  if (!audioCtx) {
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  }
  if (!outAnalyser) {
    outAnalyser = audioCtx.createAnalyser();
    outAnalyser.fftSize = 256;
    // Route Hands-Free audio through a live <audio> MediaStream element so minimized tabs & locked screens keep playing smoothly!
    let routedBg = false;
    try {
      if (audioCtx.createMediaStreamDestination) {
        _hfMediaDest = audioCtx.createMediaStreamDestination();
        outAnalyser.connect(_hfMediaDest);
        if (!_hfBgAudioEl) {
          _hfBgAudioEl = document.createElement("audio");
          _hfBgAudioEl.autoplay = true;
          _hfBgAudioEl.playsInline = true;
          _hfBgAudioEl.style.display = "none";
          document.body.appendChild(_hfBgAudioEl);
        }
        _hfBgAudioEl.srcObject = _hfMediaDest.stream;
        _hfBgAudioEl.play().catch(() => {});
        if (!_hfSilentOsc) {
          const osc = audioCtx.createOscillator();
          const g = audioCtx.createGain();
          g.gain.value = 0.00008;
          osc.frequency.value = 40;
          osc.connect(g);
          g.connect(_hfMediaDest);
          osc.start();
          _hfSilentOsc = osc;
        }
        routedBg = true;
      }
    } catch (e) {
      routedBg = false;
    }
    if (!routedBg) {
      outAnalyser.connect(audioCtx.destination);
    }
  }
  if (audioCtx.state === "suspended") {
    await audioCtx.resume().catch(() => {});
  }
  if (_hfBgAudioEl && _hfBgAudioEl.paused) {
    _hfBgAudioEl.play().catch(() => {});
  }
}

function applyMicMuteState() {
  const applyStream = (st) => {
    if (!st) return;
    st.getAudioTracks().forEach((t) => { t.enabled = !micMuted; });
  };
  applyStream(micStream);
  applyStream(filteredMic);
  applyStream(liveMicStream);
  if (muteMicBtn) {
    muteMicBtn.style.display = (liveMode || geminiLiveActive) ? "inline-flex" : "none";
    muteMicBtn.innerHTML = micMuted ? "<span>🎙️ Unmute Mic</span>" : "<span>🔇 Mute Mic</span>";
    muteMicBtn.style.background = micMuted ? "linear-gradient(135deg,#DC2626,#991B1B)" : "";
    muteMicBtn.style.color = micMuted ? "#fff" : "";
  }
}

function toggleMicMute() {
  if (!liveMode && !geminiLiveActive) return;
  micMuted = !micMuted;
  applyMicMuteState();
  if (micMuted) {
    if (liveMode) {
      clearInterval(vadTimer);
      discardRecorder();
    }
    if (!isPlayingQueue) {
      setState("", "🔇 মাইক্রোফোন মিউট করা আছে — কথা বলতে Unmute Mic চাপুন (অ্যাসিস্ট্যান্ট ব্যাকগ্রাউন্ডে সক্রিয় আছে)");
    }
  } else {
    if (liveMode && !isBusy && !isPlayingQueue) {
      recoverMobileAudio();
    } else if (geminiLiveActive) {
      setState("listening", "🎙️ মাইক্রোফোন আনমিউট হয়েছে — সরাসরি বাংলায় কথা বলুন...");
    }
  }
}

function interruptAndListen() {
  stopPlayback();
  isBusy = false;
  if (liveMode && micStream) {
    beginListeningTurn();
  } else {
    setState("", "থামানো হয়েছে — আবার কথা বলতে লাইভ বাটনে ক্লিক করুন");
  }
}

function startBargeInMonitor() {
  clearInterval(bargeTimer);
  if (!liveMode || !bargeInEnabled || !analyser) return;
  bargeLoudFrames = 0;
  const startedAt = Date.now();
  const buf = new Uint8Array(analyser.fftSize);
  bargeTimer = setInterval(() => {
    if (!liveMode || !isPlayingQueue || !bargeInEnabled || !analyser) {
      clearInterval(bargeTimer);
      return;
    }
    // 650ms grace period after playback begins to avoid speaker-onset echo self-interrupts
    if (Date.now() - startedAt < 650) return;
    analyser.getByteTimeDomainData(buf);
    let sum = 0;
    for (let i = 0; i < buf.length; i++) {
      const v = (buf[i] - 128) / 128;
      sum += v * v;
    }
    const rms = Math.sqrt(sum / buf.length);
    if (rms > Math.max(.11, Math.min(.20, ambientRms * 7.5))) {
      bargeLoudFrames++;
      if (bargeLoudFrames >= 6) {
        clearInterval(bargeTimer);
        interruptAndListen();
      }
    } else {
      bargeLoudFrames = 0;
    }
  }, 65);
}

function enqueueAudioBase64(b64) {
  if (!b64) return;
  audioQueue.push({b64, decoded:null});
  prepareNextAudio();
  if (!isPlayingQueue) {
    drainAudioQueue();
  }
}

// Decode one chunk ahead, keeping playback ordered even when decoding is not.
function prepareNextAudio() {
  const item = audioQueue[0];
  if (!item || item.decoded) return;
  const epoch = playbackEpoch;
  item.decoded = (async () => {
    await ensureAudioContextUnlocked();
    if (epoch !== playbackEpoch) return null;
    const raw = atob(item.b64);
    item.b64 = "";
    const bytes = new Uint8Array(raw.length);
    for (let i=0; i<raw.length; i++) bytes[i]=raw.charCodeAt(i);
    return audioCtx.decodeAudioData(bytes.buffer);
  })().catch(()=>null);
}

async function drainAudioQueue() {
  if (isPlayingQueue) return;
  const epoch = playbackEpoch;
  isPlayingQueue = true;
  lastActivityMs = Date.now();
  interruptBtn.style.display = "inline-block";
  setState("speaking", "🔊 Edge Assistant বাংলায় উত্তর দিচ্ছে... (কথা বলে বা Space চেপে থামাতে পারেন)");
  startBargeInMonitor();

  try {
    while (epoch === playbackEpoch && audioQueue.length > 0) {
      prepareNextAudio();
      const item = audioQueue.shift();
      prepareNextAudio();
      try {
        await ensureAudioContextUnlocked().catch(() => {});
        const audioBuffer = await Promise.race([
          item.decoded,
          new Promise((r) => setTimeout(() => r(null), 6000)),
        ]);
        if (epoch !== playbackEpoch) return;
        if (!audioBuffer) continue;
        lastActivityMs = Date.now();
        await new Promise((resolve) => {
          let settled = false;
          const finish = () => {
            if (settled) return;
            settled = true;
            clearTimeout(safetyTimer);
            if (currentBufferSource === src) currentBufferSource = null;
            lastActivityMs = Date.now();
            resolve();
          };
          const src = audioCtx.createBufferSource();
          src.buffer = audioBuffer;
          src.connect(outAnalyser || audioCtx.destination);
          currentBufferSource = src;
          src.onended = finish;
          const maxWaitMs = Math.max(3000, Math.ceil((audioBuffer.duration || 4) * 1000) + 2500);
          const safetyTimer = setTimeout(() => {
            try { src.stop(); } catch (e) {}
            finish();
          }, maxWaitMs);
          try {
            src.start(0);
          } catch (e) {
            finish();
          }
        });
      } catch (err) {
        // Skip corrupted chunk and continue seamlessly
      }
    }
  } finally {
    if (epoch === playbackEpoch) {
      isPlayingQueue = false;
      clearInterval(bargeTimer);
      interruptBtn.style.display = "none";
      if (streamFinished) {
        isBusy = false;
        if (liveMode) resumeConversation(250);
        else setState("", "উত্তর শেষ — আবার কথা বলতে লাইভ বাটনে ক্লিক করো");
      }
    }
  }
}

async function consumeNdjsonStream(response, botBubbleEl, epoch) {
  let textEvents = false;
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let leftover = "";
  let firstChunkLogged = false;
  let assembledText = "";
  let playedAnyAudio = false;
  const STREAM_IDLE_MS = 25000;

  try {
    while (true) {
      let readTimer = null;
      const readRes = await Promise.race([
        reader.read(),
        new Promise((_, reject) => {
          readTimer = setTimeout(() => reject(new Error("STREAM_TIMEOUT")), STREAM_IDLE_MS);
        }),
      ]).finally(() => clearTimeout(readTimer));
      if (epoch !== playbackEpoch) return;
      const { value, done } = readRes;
      if (done) break;
      lastActivityMs = Date.now();
      leftover += decoder.decode(value, { stream: true });
      const lines = leftover.split("\\n");
      leftover = lines.pop();

      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed) continue;
        let ev = null;
        try { ev = JSON.parse(trimmed); } catch (e) { continue; }

        if (ev.type === "text") {
          textEvents = true;
          assembledText += (assembledText ? " " : "") + ev.text;
          botBubbleEl.textContent = (ev.provider === "fallback" ? "বিকল্প AI · " : "✦ Edge Assistant · ") + assembledText;
        } else if (ev.type === "chunk") {
          if (!firstChunkLogged && ev.audio_base64 && ev.elapsed_ms) {
            firstChunkLogged = true;
            latencyBadge.textContent = "⚡ " + (ev.elapsed_ms / 1000).toFixed(1) + "s First Voice";
          }
          if (!textEvents) {
            assembledText += (assembledText ? " " : "") + (ev.text || "");
            botBubbleEl.textContent = "✦ Edge Assistant · " + assembledText;
          }
          if (ev.audio_base64) {
            playedAnyAudio = true;
            enqueueAudioBase64(ev.audio_base64);
          }
        } else if (ev.type === "done") {
          refreshApprovals();
          if (ev.actions && ev.actions.length) {
            const pills = ev.actions.map(a => `<span class="pill">✦ ${escapeText(a)}</span>`).join("") + "<br/>";
            botBubbleEl.innerHTML = pills + "<strong>✦ Edge Assistant:</strong> " + (ev.full_reply || assembledText).replace(/</g, "&lt;");
            const joined = ev.actions.join(" ");
            if (joined.includes("remember_fact")) refreshMemoryList();
            if (joined.includes("reminder")) refreshRemindersList();
            if (joined.includes("facebook") || joined.includes("proposal") || joined.includes("telegram")) { refreshExecList(); refreshDraftsFolder(); }
          }
        }
      }
    }
  } catch (err) {
    if (err && err.message === "STREAM_TIMEOUT") {
      try { await reader.cancel(); } catch (e) {}
      if (!assembledText) {
        botBubbleEl.textContent = "✦ Edge Assistant: উত্তর আসতে দেরি হওয়ায় আবার শোনার জন্য প্রস্তুত হয়েছি।";
      }
    } else {
      throw err;
    }
  } finally {
    if (epoch === playbackEpoch) {
      streamFinished = true;
      lastActivityMs = Date.now();
      if (!isPlayingQueue) interruptBtn.style.display = "none";
      // If server returned text without any audio chunks (e.g., TTS hiccup), speak via browser SpeechSynthesis so reply is NEVER silent!
      let browserSpeaking = false;
      if (!playedAnyAudio && assembledText && !document.getElementById("textOnly").checked && "speechSynthesis" in window) {
        try {
          window.speechSynthesis.cancel();
          const utt = new SpeechSynthesisUtterance(assembledText.slice(0, 450));
          utt.lang = "bn-BD";
          utt.rate = 1.05;
          utt.onend = utt.onerror = () => {
            if (epoch !== playbackEpoch || !browserSpeaking) return;
            browserSpeaking = false;
            isBusy = false;
            resumeConversation(250);
          };
          window.speechSynthesis.speak(utt);
          browserSpeaking = true;
        } catch (e) {}
      }
      if (!browserSpeaking && !isPlayingQueue && audioQueue.length === 0) {
        isBusy = false;
        if (liveMode) resumeConversation(250);
        else setState("", "উত্তর শেষ — আবার কথা বলতে ক্লিক করো");
      }
    }
  }
}

function setState(mode, msg) {
  currentMode = mode || "";
  stage.className = "stage " + currentMode;
  statusEl.textContent = msg;
}

function appendBubble(role, text, actions) {
  const div = document.createElement("div");
  if (role === "user") {
    div.className = "msg-u";
    div.textContent = "🗣️ " + text;
  } else {
    div.className = "msg-b";
    let pills = "";
    if (actions && actions.length) {
      pills = actions.map(a => `<span class="pill">✦ ${escapeText(a)}</span>`).join("") + "<br/>";
    }
    div.innerHTML = pills + "<strong>✦ Edge Assistant:</strong> " + text.replace(/</g, "&lt;");
  }
  feedEl.prepend(div);
}

function pickMimeType() {
  const types = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"];
  for (const t of types) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(t)) return t;
  }
  return "";
}

async function startLiveMode() {
  if (openingMic || liveMode || disconnected || liveOpening || geminiLiveActive) return;
  clearTimeout(_liveReconnectTimer);
  disableWake();
  const ticket = ++micEpoch;
  openingMic = true;
  try {
    // Unlock Web AudioContext synchronously inside user click gesture so future replies ALWAYS auto-play instantly!
    await ensureAudioContextUnlocked();
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
    });
    if (ticket !== micEpoch) { stream.getTracks().forEach(t=>t.stop()); return; }
    micStream = stream;
    stream.getAudioTracks()[0]?.addEventListener?.("ended", recoverMobileAudio);
    const source = audioCtx.createMediaStreamSource(micStream);
    analyser = audioCtx.createAnalyser();
    analyser.fftSize = 1024;
    if (audioCtx.createBiquadFilter && audioCtx.createMediaStreamDestination) {
      const high = audioCtx.createBiquadFilter(), low = audioCtx.createBiquadFilter();
      high.type = "highpass"; high.frequency.value = 90;
      low.type = "lowpass"; low.frequency.value = 7400;
      const output = audioCtx.createMediaStreamDestination();
      source.connect(high); high.connect(low); low.connect(output); low.connect(analyser);
      filteredMic = output.stream;
    } else source.connect(analyser);

    liveMode = true;
    speechMode.disabled = true;
    if (typeof acquireVoiceKeepAlive === "function") acquireVoiceKeepAlive("Hands-Free Bangla Voice");
    liveStartMs = Date.now();
    liveTimerEl.style.display = "inline-block";
    clearInterval(liveClockTimer);
    liveClockTimer = setInterval(() => {
      const sec = Math.floor((Date.now() - liveStartMs) / 1000);
      const mm = String(Math.floor(sec / 60)).padStart(2, "0");
      const ss = String(sec % 60).padStart(2, "0");
      liveTimerEl.textContent = "● " + mm + ":" + ss;
    }, 1000);
    startBtn.style.display = "none";
    stopBtn.style.display = "inline-block";
    micMuted = false;
    applyMicMuteState();
    lastActivityMs = Date.now();
    clearInterval(liveWatchdogTimer);
    liveWatchdogTimer = setInterval(() => {
      if (!liveMode || disconnected) return;
      if (audioCtx && audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
      if (_hfBgAudioEl && _hfBgAudioEl.paused) _hfBgAudioEl.play().catch(() => {});
      const idleMs = Date.now() - lastActivityMs;
      if (isBusy && !isPlayingQueue && idleMs > 150000) {
        // Allow time for the owner challenge and CPU transcription.
        stopPlayback();
        isBusy = false;
        lastActivityMs = Date.now();
        if (!micMuted) resumeConversation(0);
      } else if (!micMuted && !isBusy && !isPlayingQueue && (!mediaRecorder || mediaRecorder.state !== "recording")) {
        // Self-heal: mic stopped unexpectedly while idle in liveMode
        beginListeningTurn();
      }
    }, 4000);
    beginListeningTurn();
  } catch (err) {
    if (ticket !== micEpoch) return;
    stopLiveMode();
    setState("", "মাইক্রোফোন চালু করা যায়নি: " + err.message + " — ব্রাউজারে Microphone Allow করো।");
  } finally { openingMic = false; }
}

function stopLiveMode() {
  ++micEpoch;
  discardRecorder();
  liveMode = false;
  speechMode.disabled = false;
  isBusy = false;
  clearInterval(vadTimer);
  clearInterval(bargeTimer);
  clearInterval(liveClockTimer);
  clearInterval(liveWatchdogTimer);
  liveWatchdogTimer = null;
  liveTimerEl.style.display = "none";
  if (mediaRecorder && mediaRecorder.state === "recording") {
    try { mediaRecorder.stop(); } catch (e) {}
  }
  if (micStream) {
    micStream.getTracks().forEach(t => t.stop());
    filteredMic?.getTracks().forEach(t=>t.stop());
    filteredMic = null;
    micStream = null;
  }
  stopPlayback();
  if (typeof releaseVoiceKeepAlive === "function" && !geminiLiveActive) releaseVoiceKeepAlive();
  startBtn.style.display = "inline-block";
  sendNowBtn.style.display = "none";
  interruptBtn.style.display = "none";
  stopBtn.style.display = "none";
  if (!geminiLiveActive && !liveOpening) micMuted = false;
  applyMicMuteState();
  setState("", "লাইভ ভয়েস বন্ধ করা হয়েছে — আবার কথা বলতে ক্লিক করো");
}

function beginListeningTurn() {
  if (!liveMode || !micStream || isBusy || disconnected || micMuted || mediaRecorder?.state === "recording") return;
  loudFrames = 0;
  const turnStart = Date.now();
  let noiseFloor = 0.004;
  audioChunks = [];
  speechDetected = false;
  speechStartMs = 0;
  lastLoudMs = 0;

  const mime = pickMimeType();
  mediaRecorder = mime ? new MediaRecorder(filteredMic || micStream, { mimeType: mime }) : new MediaRecorder(filteredMic || micStream);
  mediaRecorder.ondataavailable = (e) => {
    if (e.data && e.data.size > 0) audioChunks.push(e.data);
  };
  mediaRecorder.onerror = () => {
    clearInterval(vadTimer);
    sendNowBtn.style.display = "none";
    if (liveMode && !isBusy && !disconnected) {
      setTimeout(beginListeningTurn, 400);
    }
  };
  mediaRecorder.onstop = () => {
    sendNowBtn.style.display = "none";
    if (!liveMode || disconnected || isBusy) return;
    const blob = new Blob(audioChunks, { type: mime || "audio/webm" });
    if (blob.size > 1500 && speechDetected) {
      uploadAudioBlob(blob, mime || "audio/webm");
    } else if (liveMode && !isBusy) {
      beginListeningTurn();
    }
  };

  mediaRecorder.start(250);
  lastActivityMs = Date.now();
  setState("listening", "🎙️ শুনছি... এখন বাংলায় বা বাংলিশে কথা বলো");

  const buf = new Uint8Array(analyser.fftSize);
  clearInterval(vadTimer);
  vadTimer = setInterval(() => {
    if (!liveMode || isBusy || !analyser) return;
    analyser.getByteTimeDomainData(buf);
    let sum = 0;
    for (let i = 0; i < buf.length; i++) {
      const v = (buf[i] - 128) / 128;
      sum += v * v;
    }
    const rms = Math.sqrt(sum / buf.length);

    const now = Date.now();
    // Auto-send after 15s of continuous speech (prevents noisy-room infinite recording), or recycle silent buffer after 45s
    const limit = speechMode.value === "guest" ? 9500 : 19000;
    if ((speechDetected && (now - speechStartMs) > 15000) || (now - turnStart) > limit) {
      clearInterval(vadTimer);
      if (mediaRecorder && mediaRecorder.state === "recording") mediaRecorder.stop();
      return;
    }
    const gate = Math.max(0.008, Math.min(0.032, noiseFloor * 2.4));
    if (!speechDetected && rms < gate) ambientRms = noiseFloor = 0.88*noiseFloor + 0.12*rms;
    if (rms > (speechDetected ? gate*0.72 : gate)) {
      loudFrames++;
      if (!speechDetected && loudFrames >= 2) {
        speechDetected = true;
        speechStartMs = now;
        sendNowBtn.style.display = "inline-block";
        setState("recording", "🔴 তোমার কথা রেকর্ড হচ্ছে... শেষ হলে এক সেকেন্ড চুপ থাকো");
      }
      lastLoudMs = now;
    } else {
      loudFrames = 0;
      if (speechDetected && (now - speechStartMs) > 450 && (now - lastLoudMs) > 800) {
        clearInterval(vadTimer);
        if (mediaRecorder && mediaRecorder.state === "recording") {
          mediaRecorder.stop();
        }
      }
    }
  }, 80);
}

""" + Path(__file__).with_name("owner_prompt.js").read_text(encoding="utf-8") + """
async function uploadAudioBlob(blob, mimeType) {
  isBusy = true;
  streamFinished = false;
  audioQueue = [];
  setState("thinking", "✦ শুনছি ও সাথে সাথে উত্তর তৈরি করছি...");
  const formData = new FormData();
  const ext = mimeType.includes("mp4") ? "m4a" : "webm";
  formData.append("audio", blob, "voice." + ext);
  formData.append("session_id", sessionId);
  formData.append("voice", voiceSelect.value);
  formData.append("rate", rateSelect.value);

  appendBubble("user", "🎙️ (তোমার বাংলা ভয়েস)");
  const botEl = document.createElement("div");
  botEl.className = "msg-b";
  botEl.innerHTML = "<strong>✦ Edge Assistant:</strong> ...";
  feedEl.prepend(botEl);

  const epoch = playbackEpoch;
  lastActivityMs = Date.now();
  interruptBtn.style.display = "inline-block";
  let fetchTimeout = null;
  let timedOut = false;
  try {
    activeAbort = new AbortController();
    const signal = activeAbort.signal;
    fetchTimeout = setTimeout(() => {
      timedOut = true;
      try { activeAbort.abort(); } catch (e) {}
    }, 120000);
    if (speechMode.value === "guest") {
      const guest = new FormData();
      guest.set("audio",blob,"guest."+ext);
      const response = await edgeFetch(API_BASE+"/voice/guest",{method:"POST",body:guest,signal});
      const data = await response.json();
      clearTimeout(fetchTimeout);
      if (epoch !== playbackEpoch) return;
      botEl.textContent = response.ok ? "অতিথি · "+data.reply : (data.detail || "আবার চেষ্টা করুন।");
      stopLiveMode();
      return;
    }
    formData.set("recognition",speechMode.value || "auto");
    formData.set("clean_noise",cleanVoice.checked ? "true" : "false");
    const sendClip = () => edgeFetch(API_BASE + "/voice/chat_audio_stream", {
      method: "POST", body: formData, signal
    });
    let resp = await sendClip();
    clearTimeout(fetchTimeout);
    fetchTimeout = null;
    lastActivityMs = Date.now();
    if (resp.status === 428) {
      if (epoch !== playbackEpoch) return;
      setState("", "মালিকের অনুমতি প্রয়োজন");
      const {detail} = await resp.json().catch(()=>({}));
      let pin = await askOwner(blob,signal,detail);
      if (signal.aborted || epoch !== playbackEpoch) return;
      if (pin instanceof Blob) {
        setState("thinking","কণ্ঠ ও পাঁচটি অঙ্ক যাচাই করছি…");
        formData.set("proof",pin,"live.webm");
        lastActivityMs = Date.now();
        try { resp = await sendClip(); } finally { formData.delete("proof"); }
        if (signal.aborted || epoch !== playbackEpoch) return;
        if (resp.ok) return await consumeNdjsonStream(resp,botEl,epoch);
        if (![422,428,503].includes(resp.status)) throw Error("যাচাই করা যায়নি।");
        pin = await askOwner(blob,signal,"লাইভ যাচাই হয়নি। রেকর্ড শুনে PIN দিন।");
      }
      if (signal.aborted || epoch !== playbackEpoch) return;
      if (!pin) throw new Error("অনুমতি দেওয়া হয়নি। অডিও বাদ দেওয়া হয়েছে।");
      if (pin === "guest") {
        const guestData = new FormData();
        guestData.set("audio",blob,"question.webm");
        setState("thinking","অতিথির প্রশ্ন শুনছি…");
        const response = await edgeFetch(API_BASE+"/voice/guest",{method:"POST",body:guestData,signal});
        const answer = await response.json();
        if (epoch !== playbackEpoch) return;
        if (!response.ok) throw Error(answer.detail || "অতিথির প্রশ্ন বোঝা যায়নি।");
        botEl.textContent = "অতিথি · "+answer.reply;
        stopLiveMode();
        return;
      }
      lastActivityMs = Date.now();
      formData.set("owner_pin",pin);
      try { resp = await sendClip(); } finally { formData.delete("owner_pin"); }
    }
    if (!resp.ok) {
      const reason = await resp.json().catch(()=>({}));
      throw new Error(typeof reason.detail === "string" ? reason.detail : "Voice error " + resp.status);
    }
    await consumeNdjsonStream(resp, botEl, epoch);
  } catch (err) {
    clearTimeout(fetchTimeout);
    if (epoch !== playbackEpoch) return;
    if (err.name === "AbortError") {
      if (!timedOut) return;
      isBusy = false;
      streamFinished = true;
      botEl.textContent = "✦ Edge Assistant: উত্তর আসতে দেরি হয়েছিল—আবার বলুন, আমি শুনছি।";
      if (liveMode) resumeConversation(500);
      else setState("", "আবার চেষ্টা করো");
      return;
    }
    if (err instanceof TypeError) { botEl.textContent = "সংযোগ বিচ্ছিন্ন হয়েছে।"; loseConnection(); return; }
    isBusy = false;
    streamFinished = true;
    botEl.textContent = "✦ Edge Assistant: সমস্যা হয়েছে: " + err.message;
    if (liveMode) resumeConversation(1000);
    else setState("", "আবার চেষ্টা করো");
  }
}

async function sendText(text) {
  const clean = (text || "").trim();
  if (!clean) return;
  const speak = !document.getElementById("textOnly").checked;
  if (!speak && geminiLiveActive) {
    textInput.value = clean;
    setState("", "শুধু টেক্সটে উত্তর পেতে আগে লাইভ কল শেষ করুন।");
    return;
  }
  if (geminiLiveActive && geminiLiveWs && geminiLiveWs.readyState === 1) {
    flushLiveAudio();
    appendBubble("user", clean);
    geminiLiveWs.send(JSON.stringify({ type: "text", text: clean, immediate: true }));
    setState("thinking", "✦ লাইভ কলে উত্তর আসছে...");
    return;
  }
  if (disconnected) {
    textInput.value = clean;
    setState("", "সংযোগ ফিরলে নিজে আবার পাঠান।");
    return;
  }
  disableWake();
  discardRecorder();
  if (speak) await ensureAudioContextUnlocked();
  stopPlayback();
  isBusy = true;
  streamFinished = false;
  clearInterval(vadTimer);
  if (mediaRecorder && mediaRecorder.state === "recording") {
    speechDetected = false;
    try { mediaRecorder.stop(); } catch (e) {}
  }

  appendBubble("user", clean);
  const botEl = document.createElement("div");
  botEl.className = "msg-b";
  botEl.innerHTML = "<strong>✦ Edge Assistant:</strong> ...";
  feedEl.prepend(botEl);
  setState("thinking", "✦ সাথে সাথে উত্তর তৈরি হচ্ছে...");

  const epoch = playbackEpoch;
  interruptBtn.style.display = "inline-block";
  try {
    activeAbort = new AbortController();
    const resp = await edgeFetch(API_BASE + "/voice/chat_stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text: clean,
        speak,
        session_id: sessionId,
        voice: voiceSelect.value,
        rate: rateSelect.value
      }),
      signal: activeAbort.signal
    });
    if (!resp.ok) throw new Error("Stream error " + resp.status);
    await consumeNdjsonStream(resp, botEl, epoch);
  } catch (err) {
    if (epoch !== playbackEpoch || err.name === "AbortError") return;
    if (err instanceof TypeError) { botEl.textContent = "সংযোগ বিচ্ছিন্ন হয়েছে।"; loseConnection(); return; }
    isBusy = false;
    streamFinished = true;
    botEl.textContent = "✦ Edge Assistant: সমস্যা হয়েছে: " + err.message;
    setState("", "আবার চেষ্টা করো");
  }
}

startBtn.addEventListener("click", startLiveMode);
stopBtn.addEventListener("click", stopLiveMode);
if (muteMicBtn) muteMicBtn.addEventListener("click", toggleMicMute);
interruptBtn.addEventListener("click", interruptAndListen);
bargeToggleBtn.addEventListener("click", () => {
  bargeInEnabled = !bargeInEnabled;
  if (isPlayingQueue) startBargeInMonitor();
  bargeToggleBtn.textContent = bargeInEnabled ? "⚡ Barge-In: ON" : "⚡ Barge-In: OFF";
  bargeToggleBtn.classList.toggle("off", !bargeInEnabled);
});
orbBtn.addEventListener("click", () => {
  if (geminiLiveActive) {
    if (liveAudioNodes.length > 0) flushLiveAudio();
    else stopGeminiLiveCall();
  } else if (isPlayingQueue || isBusy) {
    interruptAndListen();
  } else if (liveMode) {
    stopLiveMode();
  } else {
    startGeminiLiveCall();
  }
});
document.addEventListener("keydown", (e) => {
  if (e.code === "KeyM" && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") {
    if (liveMode || geminiLiveActive) {
      e.preventDefault();
      toggleMicMute();
    }
    return;
  }
  if (e.code === "Space" && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") {
    if (isPlayingQueue || isBusy) {
      e.preventDefault();
      interruptAndListen();
    }
  }
});
sendNowBtn.addEventListener("click", () => {
  clearInterval(vadTimer);
  speechDetected = true;
  if (mediaRecorder && mediaRecorder.state === "recording") mediaRecorder.stop();
});
textSendBtn.addEventListener("click", () => {
  const v = textInput.value;
  textInput.value = "";
  sendText(v);
});
textInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    const v = textInput.value;
    textInput.value = "";
    sendText(v);
  }
});

// --- Long-Term Business Memory Panel ---
function escapeText(value) {
  const node = document.createElement("span");
  node.textContent = String(value ?? "");
  return node.innerHTML;
}

async function refreshMemoryList() {
  try {
    const r = await edgeFetch(API_BASE + "/voice/memory");
    const d = await r.json();
    const facts = d.facts || [];
    if (!facts.length) {
      memList.innerHTML = "<div style='color:#9AA0A6;font-size:0.86rem;'>এখনো কোনো মেমোরি সেভ নেই। নিচে যোগ করুন অথবা ভয়েসে বলুন: 'মনে রাখো, আমার চ্যানেলের নাম ...'</div>";
      return;
    }
    memList.innerHTML = facts.map(f =>
      `<div class="mem-row"><span><strong>[${escapeText(f.category)}] ${escapeText(f.fact_key)}:</strong> ${escapeText(f.fact_value)}</span>` +
      `<button class="mem-del" onclick="deleteMemory(${f.id})">✕</button></div>`
    ).join("");
  } catch (e) {
    memList.textContent = "মেমোরি লোড করতে সমস্যা হয়েছে।";
  }
}

async function deleteMemory(id) {
  await edgeFetch(API_BASE + "/voice/memory/" + id, { method: "DELETE" });
  refreshMemoryList();
}

memToggleBtn.addEventListener("click", () => {
  const open = memoryPanel.style.display === "block";
  memoryPanel.style.display = open ? "none" : "block";
  if (!open) refreshMemoryList();
});

memSaveBtn.addEventListener("click", async () => {
  if (!memKey.value.trim() || !memVal.value.trim()) return;
  const saveFact = needsPin => edgeFetch(API_BASE + "/voice/memory", {
    method: "POST", needsPin,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ category: memCat.value, fact_key: memKey.value.trim(), fact_value: memVal.value.trim() })
  });
  try {
    let result = await saveFact(false);
    if (result.status===428) result=await saveFact(true);
    if (!result.ok) {
      const reason=await result.json().catch(()=>({}));
      appendBubble("bot",typeof reason.detail==="string" ? reason.detail : "মেমোরি সেভ হয়নি।");
      return;
    }
  } catch { appendBubble("bot","সেভ হয়েছে কি না নিশ্চিত হওয়া যায়নি। তালিকা দেখুন।"); return; }
  memKey.value = "";
  memVal.value = "";
  refreshMemoryList();
});

// --- Multimodal Vision: Photo Studio Shot / Thumbnail / Document Voice Review ---
visionBtn.addEventListener("click", async () => {
  await ensureAudioContextUnlocked();
  visionInput.click();
});

visionInput.addEventListener("change", async () => {
  const file = visionInput.files && visionInput.files[0];
  if (!file) return;
  visionInput.value = "";

  await ensureAudioContextUnlocked();
  disableWake();
  discardRecorder();
  stopPlayback();
  const epoch = playbackEpoch;
  activeAbort = new AbortController();
  interruptBtn.style.display = "inline-block";
  isBusy = true;
  streamFinished = true;
  const q = textInput.value.trim();
  textInput.value = "";

  appendBubble("user", "📷 " + file.name + (q ? " — " + q : " (ছবি/ডকুমেন্ট রিভিউ)"));
  setState("thinking", "✦ ছবিটি বিশ্লেষণ করছি বস...");

  const fd = new FormData();
  fd.append("image", file, file.name);
  fd.append("question", q);
  fd.append("session_id", sessionId);
  fd.append("voice", voiceSelect.value);
  fd.append("rate", rateSelect.value);

  try {
    const resp = await edgeFetch(API_BASE + "/voice/chat_vision", { method: "POST", signal: activeAbort.signal, body: fd });
    const data = await resp.json();
    if (epoch !== playbackEpoch) return;
    if (!resp.ok) throw new Error(data.detail || "Vision API error");
    if (data.latency_ms) latencyBadge.textContent = "⚡ " + (data.latency_ms / 1000).toFixed(1) + "s";
    appendBubble("bot", data.reply_text || "", data.actions_triggered || []);
    if (data.audio_base64) {
      enqueueAudioBase64(data.audio_base64);
    } else {
      isBusy = false;
      setState("", "রিভিউ সম্পূর্ণ");
    }
  } catch (err) {
    if (epoch !== playbackEpoch) return;
    isBusy = false;
    appendBubble("bot", "ছবি রিভিউ করতে সমস্যা হয়েছে: " + err.message);
    setState("", "আবার চেষ্টা করুন");
  } finally {
    if (epoch === playbackEpoch && !isPlayingQueue) {
      interruptBtn.style.display = "none";
      if (liveMode) beginListeningTurn();
    }
  }
});

// --- Proactive Daily Executive Briefing ---
async function triggerDailyBriefing() {
  await ensureAudioContextUnlocked();
  disableWake();
  discardRecorder();
  stopPlayback();
  const epoch = playbackEpoch;
  activeAbort = new AbortController();
  interruptBtn.style.display = "inline-block";
  isBusy = true;
  streamFinished = true;
  appendBubble("user", "☀️ আজকের ডেইলি এক্সিকিউটিভ ব্রিফিং দাও");
  setState("thinking", "✦ আজকের ডেইলি ব্রিফিং তৈরি করছি বস...");

  try {
    const resp = await edgeFetch(API_BASE + "/voice/briefing", {
      method: "POST", signal: activeAbort.signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        voice: voiceSelect.value,
        rate: rateSelect.value
      })
    });
    const data = await resp.json();
    if (epoch !== playbackEpoch) return;
    if (!resp.ok) throw new Error(data.detail || "Briefing API error");
    if (data.latency_ms) latencyBadge.textContent = "⚡ " + (data.latency_ms / 1000).toFixed(1) + "s";
    appendBubble("bot", data.reply_text || "", data.actions_triggered || []);
    if (data.audio_base64) {
      enqueueAudioBase64(data.audio_base64);
    } else {
      isBusy = false;
      setState("", "ডেইলি ব্রিফিং সম্পূর্ণ");
    }
  } catch (err) {
    if (epoch !== playbackEpoch) return;
    isBusy = false;
    appendBubble("bot", "ব্রিফিং তৈরি করতে সমস্যা হয়েছে: " + err.message);
    setState("", "আবার চেষ্টা করুন");
  } finally {
    if (epoch === playbackEpoch && !isPlayingQueue) {
      interruptBtn.style.display = "none";
      if (liveMode) beginListeningTurn();
    }
  }
}

briefingBtn.addEventListener("click", triggerDailyBriefing);

// --- Smart Reminders Panel & Proactive 30s Alert Poller ---
async function refreshRemindersList() {
  try {
    const r = await edgeFetch(API_BASE + "/voice/reminders?status=pending");
    const d = await r.json();
    const items = d.reminders || [];
    remCountBadge.textContent = items.length ? "(" + items.length + ")" : "";
    if (!items.length) {
      remList.innerHTML = "<div style='color:#9AA0A6;font-size:0.86rem;'>কোনো পেন্ডিং রিমাইন্ডার নেই। নিচে যোগ করুন অথবা ভয়েসে বলুন: 'বিকাল ৫টায় ক্লায়েন্টের অ্যালবাম ডেলিভারির রিমাইন্ডার সেট করো'</div>";
      return;
    }
    remList.innerHTML = items.map(item =>
      `<div class="mem-row">` +
      `<span><strong>[${escapeText(item.category)}] ${escapeText(item.title)}</strong> <span style="color:#8AB4F8;font-size:0.80rem;">(${escapeText(item.due_at)})</span></span>` +
      `<span>` +
      `<button class="mem-del" style="color:#81C995;margin-right:8px;" title="সম্পন্ন" onclick="completeReminder(${item.id})">✓</button>` +
      `<button class="mem-del" title="মুছুন" onclick="deleteReminder(${item.id})">✕</button>` +
      `</span></div>`
    ).join("");
  } catch (e) {
    remList.textContent = "রিমাইন্ডার লোড করতে সমস্যা হয়েছে।";
  }
}

async function completeReminder(id) {
  await edgeFetch(API_BASE + "/voice/reminders/" + id + "/done", { method: "POST" });
  refreshRemindersList();
}

async function deleteReminder(id) {
  await edgeFetch(API_BASE + "/voice/reminders/" + id, { method: "DELETE" });
  refreshRemindersList();
}

remToggleBtn.addEventListener("click", () => {
  const open = reminderPanel.style.display === "block";
  reminderPanel.style.display = open ? "none" : "block";
  if (!open) {
    if (!remDue.value) {
      const now = new Date(Date.now() + 3600000);
      const pad = n => String(n).padStart(2, "0");
      remDue.value = now.getFullYear() + "-" + pad(now.getMonth() + 1) + "-" + pad(now.getDate()) + "T" + pad(now.getHours()) + ":" + pad(now.getMinutes());
    }
    refreshRemindersList();
  }
});

remSaveBtn.addEventListener("click", async () => {
  if (!remTitle.value.trim()) return;
  await edgeFetch(API_BASE + "/voice/reminders", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: remTitle.value.trim(),
      due_at: remDue.value ? remDue.value.replace("T", " ") : "",
      category: remCat.value,
      priority: remPrio.value
    })
  });
  remTitle.value = "";
  refreshRemindersList();
});

let checkingReminders = false;
async function checkDueReminders() {
  if (checkingReminders || isBusy || isPlayingQueue || disconnected || liveMode || wake || document.hidden) return;
  checkingReminders = true;
  const epoch = playbackEpoch;
  try {
    const resp = await edgeFetch(API_BASE + "/voice/reminders/check_due", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        voice: voiceSelect.value,
        rate: rateSelect.value
      })
    });
    if (!resp.ok) return;
    const data = await resp.json();
    const alerts = data.alerts || [];
    if (!alerts.length) return;
    const canSpeak = epoch === playbackEpoch && !liveMode && !wake && !isBusy &&
      !isPlayingQueue && !document.hidden && !disconnected;
    refreshRemindersList();
    for (const al of alerts) {
      appendBubble("bot", "⏰ [রিমাইন্ডার অ্যালার্ট] " + (al.alert_text || al.title), ["proactive_reminder_alert"]);
      if (canSpeak && al.audio_base64) {
        streamFinished = true;
        enqueueAudioBase64(al.audio_base64);
      }
    }
  } catch (e) {} finally { checkingReminders = false; }
}

// Initial pending count load + proactive check every 30s
refreshRemindersList();
setInterval(checkDueReminders, 30000);

// --- Executive Actions Panel (FB Offer Posts, Client Proposals, 1-Click Publish & Telegram) ---
let _execCache = {};

async function refreshExecList() {
  try {
    const r = await edgeFetch(API_BASE + "/voice/actions");
    const d = await r.json();
    const items = d.deliverables || [];
    _execCache = {};
    if (!items.length) {
      execList.innerHTML = "<div style='color:#9AA0A6;font-size:0.86rem;'>এখনো কোনো ড্রাফট নেই। উপরে তৈরি করুন অথবা ভয়েসে বলুন: 'ফটো স্টুডিওর জন্য একটা ফেসবুক অফার পোস্ট লিখে দাও'</div>";
      return;
    }
    execList.innerHTML = items.map(it => {
      _execCache[it.id] = it.content || "";
      const safeTitle = (it.title || "").replace(/</g, "&lt;");
      const safePreview = (it.content || "").replace(/</g, "&lt;");
      return (
        `<div style="background:#131419;border:1px solid rgba(255,255,255,0.08);border-radius:12px;padding:10px 12px;margin-bottom:8px;">` +
        `<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:6px;flex-wrap:wrap;">` +
        `<strong style="color:#C58AF9;font-size:0.88rem;">#${it.id} ${safeTitle} <span style="color:#81C995;font-size:0.76rem;">[${escapeText(it.status)}]</span></strong>` +
        `<span style="display:flex;gap:6px;flex-wrap:wrap;">` +
        `<button class="chip" style="padding:4px 10px;min-height:28px;font-size:0.78rem;" onclick="copyExec(${it.id})">📋 কপি</button>` +
        `<button class="chip" style="padding:4px 10px;min-height:28px;font-size:0.78rem;" onclick="pubExecFB(${it.id})">📘 FB পাবলিশ</button>` +
        `<button class="chip" style="padding:4px 10px;min-height:28px;font-size:0.78rem;" onclick="sendExecTG(${it.id})">✈️ টেলিগ্রাম</button>` +
        `<button class="mem-del" onclick="delExec(${it.id})">✕</button>` +
        `</span></div>` +
        `<div style="white-space:pre-wrap;font-size:0.84rem;color:#D5D8E0;max-height:130px;overflow-y:auto;">${safePreview}</div>` +
        `</div>`
      );
    }).join("");
  } catch (e) {
    execList.textContent = "ড্রাফট লোড করতে সমস্যা হয়েছে।";
  }
}

function copyExec(id) {
  const txt = _execCache[id] || "";
  if (navigator.clipboard && txt) {
    navigator.clipboard.writeText(txt);
    setState("", "📋 কপি করা হয়েছে — এখনই WhatsApp বা Facebook-এ পেস্ট করুন!");
  }
}

async function pubExecFB(id) {
  setState("thinking", "📘 পোস্ট যাচাই করা হচ্ছে...");
  const r = await edgeFetch(API_BASE + "/voice/actions/" + id + "/publish_fb", { method: "POST" });
  const d = await r.json();
  if (d.status==="awaiting_approval") { await refreshApprovals(); setState("", "পোস্টটি যাচাই করে অনুমোদন দিন।"); return; }
  setState("", d.status === "published" ? "✅ ফেসবুক পেজে পাবলিশ হয়েছে!" : ("⚠️ " + (d.message || "পাবলিশ হয়নি")));
  refreshExecList();
}

async function sendExecTG(id) {
  setState("thinking", "✈️ বার্তা যাচাই করা হচ্ছে...");
  const r = await edgeFetch(API_BASE + "/voice/actions/" + id + "/telegram", { method: "POST" });
  const d = await r.json();
  if (d.status==="awaiting_approval") { await refreshApprovals(); setState("", "বার্তাটি যাচাই করে অনুমোদন দিন।"); return; }
  setState("", d.status === "sent" ? "✅ টেলিগ্রামে পাঠানো হয়েছে!" : ("⚠️ " + (d.message || "পাঠানো যায়নি")));
  refreshExecList();
}

async function delExec(id) {
  await edgeFetch(API_BASE + "/voice/actions/" + id, { method: "DELETE" });
  refreshExecList();
}

execToggleBtn.addEventListener("click", () => {
  const open = execPanel.style.display === "block";
  execPanel.style.display = open ? "none" : "block";
  if (!open) refreshExecList();
});

// --- Real-Time Drafts Folder Browser (List + Live Full Details & Editor) ---
let _draftItems = [];
let _selectedDraftId = null;

async function refreshDraftsFolder() {
  try {
    const params = new URLSearchParams({
      action_type: draftsFilter ? draftsFilter.value : "all",
      q: draftsSearch ? draftsSearch.value.trim() : ""
    });
    const r = await edgeFetch(API_BASE + "/voice/actions?" + params.toString());
    const d = await r.json();
    _draftItems = d.deliverables || [];
    if (draftsCountBadge) draftsCountBadge.textContent = _draftItems.length ? "(" + _draftItems.length + ")" : "";
    if (draftsDirLabel && d.drafts_dir) draftsDirLabel.textContent = d.drafts_dir;
    if (!draftsFolderList) return;

    if (!_draftItems.length) {
      draftsFolderList.innerHTML = "<div style='color:#94A3B8;font-size:0.84rem;padding:8px;'>ড্রাফট ফোল্ডার খালি। এজেন্টকে ভয়েসে বলুন: 'ফটো স্টুডিওর জন্য ফেসবুক পোস্ট বা ক্লায়েন্ট প্রপোজাল ড্রাফট করো'</div>";
      draftDetailBox.innerHTML = "<div style='color:#94A3B8;font-size:0.86rem;'>এখনো কোনো ড্রাফট পাওয়া যায়নি।</div>";
      return;
    }

    if (!_selectedDraftId || !_draftItems.some(x => x.id === _selectedDraftId)) {
      _selectedDraftId = _draftItems[0].id;
    }

    draftsFolderList.innerHTML = _draftItems.map(it => {
      const active = it.id === _selectedDraftId;
      const icon = it.action_type === "client_proposal" ? "💼" : "📘";
      const safeTitle = (it.title || "").replace(/</g, "&lt;");
      return (
        `<div class="draft-item ${active ? "active" : ""}" onclick="selectDraftItem(${it.id})">` +
        `<div class="draft-title">${icon} #${it.id} ${safeTitle}</div>` +
        `<div class="draft-meta">` +
        `<span>${escapeText(it.status)} · ${it.word_count || 0} words</span>` +
        `<span>${escapeText(it.created_at || "")}</span>` +
        `</div></div>`
      );
    }).join("");

    renderSelectedDraftDetail();
  } catch (e) {
    if (draftsFolderList) draftsFolderList.textContent = "ড্রাফট লোড করতে সমস্যা হয়েছে।";
  }
}

function selectDraftItem(id) {
  _selectedDraftId = id;
  refreshDraftsFolder();
}

function renderSelectedDraftDetail() {
  const it = _draftItems.find(x => x.id === _selectedDraftId);
  if (!it || !draftDetailBox) return;
  const safeTitle = (it.title || "").replace(/"/g, "&quot;").replace(/</g, "&lt;");
  const safeContent = (it.content || "").replace(/</g, "&lt;");
  const safeFile = (it.file_name || "draft.md").replace(/</g, "&lt;");
  draftDetailBox.innerHTML =
    `<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">` +
    `<span class="draft-file-pill">📄 drafts/${safeFile} · ${escapeText(it.status)}</span>` +
    `<span style="font-size:0.78rem;color:var(--muted);font-weight:500;">${it.word_count || 0} words · ${it.char_count || 0} chars · ${escapeText(it.created_at || "")}</span>` +
    `</div>` +
    `<label class="pro-field-label" for="draftEditTitle">শিরোনাম (Title)</label>` +
    `<input id="draftEditTitle" class="pro-input" type="text" value="${safeTitle}" style="font-weight:600;margin-bottom:4px;" />` +
    `<label class="pro-field-label" for="draftEditContent">সম্পূর্ণ ড্রাফট কন্টেন্ট (এডিটযোগ্য)</label>` +
    `<textarea id="draftEditContent" class="pro-textarea" rows="10" style="resize:vertical;margin-bottom:12px;">${safeContent}</textarea>` +
    `<div style="display:flex;flex-wrap:wrap;gap:8px;">` +
    `<button class="chip pro-save-btn" onclick="saveDraftEdit(${it.id})">💾 সেভ করুন</button>` +
    `<button class="chip" onclick="copySelectedDraft()">📋 কপি</button>` +
    `<button class="chip" onclick="pubExecFB(${it.id}).then(refreshDraftsFolder)">📘 FB পাবলিশ</button>` +
    `<button class="chip" onclick="sendExecTG(${it.id}).then(refreshDraftsFolder)">✈️ টেলিগ্রাম</button>` +
    `<button class="chip pro-danger-btn" onclick="delDraftItem(${it.id})">🗑️ ডিলিট</button>` +
    `</div>`;
}

async function saveDraftEdit(id) {
  const tEl = document.getElementById("draftEditTitle");
  const cEl = document.getElementById("draftEditContent");
  if (!tEl || !cEl) return;
  await edgeFetch(API_BASE + "/voice/actions/" + id, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: tEl.value.trim(), content: cEl.value })
  });
  setState("", "💾 ড্রাফট আপডেট ও সেভ করা হয়েছে!");
  refreshDraftsFolder();
}

function copySelectedDraft() {
  const cEl = document.getElementById("draftEditContent");
  if (cEl && navigator.clipboard) {
    navigator.clipboard.writeText(cEl.value);
    setState("", "📋 ড্রাফট কপি করা হয়েছে!");
  }
}

async function delDraftItem(id) {
  await edgeFetch(API_BASE + "/voice/actions/" + id, { method: "DELETE" });
  _selectedDraftId = null;
  refreshDraftsFolder();
  refreshExecList();
}

if (draftsToggleBtn) {
  draftsToggleBtn.addEventListener("click", () => {
    const open = draftsPanel.style.display === "block";
    draftsPanel.style.display = open ? "none" : "block";
    if (!open) refreshDraftsFolder();
  });
}
if (draftsFilter) draftsFilter.addEventListener("change", refreshDraftsFolder);
if (draftsSearch) draftsSearch.addEventListener("input", refreshDraftsFolder);
if (draftsRefreshBtn) draftsRefreshBtn.addEventListener("click", refreshDraftsFolder);

// Initial badge count + live refresh every 15s while Drafts Folder is open
refreshDraftsFolder();
setInterval(() => {
  if (draftsPanel && draftsPanel.style.display === "block") refreshDraftsFolder();
}, 15000);

execRunBtn.addEventListener("click", async () => {
  const t = execTopic.value.trim();
  if (!t) return;
  await ensureAudioContextUnlocked();
  disableWake();
  discardRecorder();
  stopPlayback();
  const epoch = playbackEpoch;
  activeAbort = new AbortController();
  interruptBtn.style.display = "inline-block";
  isBusy = true;
  streamFinished = true;
  setState("thinking", "⚡ এক্সিকিউটিভ ড্রাফট তৈরি করছি বস...");

  const isPost = execType.value === "fb_post";
  const endpoint = isPost ? "/voice/actions/fb_post" : "/voice/actions/proposal";
  const payload = isPost
    ? { topic: t, offer_details: execDetail.value.trim(), publish_now: false, voice: voiceSelect.value, rate: rateSelect.value }
    : { client_name: t, service_type: execDetail.value.trim() || "ফটো স্টুডিও সার্ভিস", package_or_budget: "", voice: voiceSelect.value, rate: rateSelect.value };

  try {
    const resp = await edgeFetch(API_BASE + endpoint, {
      method: "POST", signal: activeAbort.signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await resp.json();
    if (epoch !== playbackEpoch) return;
    if (!resp.ok) throw new Error(data.detail || "Action API error");
    execTopic.value = "";
    execDetail.value = "";
    refreshExecList();
    appendBubble("bot", data.reply_text || "তৈরি হয়ে গেছে বস।", [isPost ? "create_facebook_post_draft" : "create_client_proposal"]);
    if (data.audio_base64) enqueueAudioBase64(data.audio_base64);
    else { isBusy = false; setState("", "সম্পন্ন হয়েছে বস"); }
  } catch (err) {
    if (epoch !== playbackEpoch) return;
    isBusy = false;
    appendBubble("bot", "অ্যাকশন চালাতে সমস্যা হয়েছে: " + err.message);
    setState("", "আবার চেষ্টা করুন");
  } finally {
    if (epoch === playbackEpoch && !isPlayingQueue) {
      interruptBtn.style.display = "none";
      if (liveMode) beginListeningTurn();
    }
  }
});

// --- Mobile PWA Registration & 1-Tap Install Prompt (Android + iPhone) ---
const pwaInstallBtn = document.getElementById("pwaInstallBtn");
let deferredInstallPrompt = null;
const isStandalonePwa = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
const isIosDevice = /iphone|ipad|ipod/i.test(window.navigator.userAgent);

if ("serviceWorker" in navigator && window.self === window.top) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  deferredInstallPrompt = e;
  if (!isStandalonePwa && pwaInstallBtn) {
    pwaInstallBtn.style.display = "inline-block";
  }
});

if (isIosDevice && !isStandalonePwa && pwaInstallBtn) {
  pwaInstallBtn.style.display = "inline-block";
}

if (pwaInstallBtn) {
  pwaInstallBtn.addEventListener("click", async () => {
    if (deferredInstallPrompt) {
      deferredInstallPrompt.prompt();
      const choice = await deferredInstallPrompt.userChoice;
      if (choice && choice.outcome === "accepted") {
        pwaInstallBtn.style.display = "none";
      }
      deferredInstallPrompt = null;
    } else if (isIosDevice) {
      setState("", "📲 আইফোনে ইনস্টল করতে Safari-র Share (↑) বাটনে ট্যাপ করে 'Add to Home Screen' সিলেক্ট করুন।");
    }
  });
}

// --- Light / Dark Theme Switcher (Default: Crisp Light matching reference UI) ---
const themeToggleBtn = document.getElementById("themeToggleBtn");
function applyEdgeTheme(mode) {
  const isLight = mode !== "dark";
  document.body.classList.toggle("theme-light", isLight);
  if (themeToggleBtn) themeToggleBtn.textContent = isLight ? "🌙" : "☀️";
  document.getElementById("mobileTheme").textContent = themeToggleBtn.textContent;
  const metaTheme = document.querySelector("meta[name='theme-color']");
  if (metaTheme) metaTheme.setAttribute("content", isLight ? "#FFFFFF" : "#0B0F19");
}
if (!document.body.classList.contains("embedded")) {
  applyEdgeTheme(localStorage.getItem("edge_theme") || "light");
  themeToggleBtn.addEventListener("click", () => {
    const next = document.body.classList.contains("theme-light") ? "dark" : "light";
    localStorage.setItem("edge_theme", next);
    applyEdgeTheme(next);
  });
}

// --- Load Real Recent Videos into 3-Card Home Strip ---
async function loadRecentVideos() {
  const grid = document.getElementById("recentVideosGrid");
  if (!grid) return;
  try {
    const r = await edgeFetch(API_BASE + "/media/recent_videos?limit=3");
    if (!r.ok) throw Error();
    const d = await r.json();
    const vids = d.videos || [];
    if (!vids.length) {
      grid.innerHTML = "<div class='rv-card'><div class='rv-title' style='color:var(--muted);'>এখনো কোনো ভিডিও তৈরি হয়নি — New video বাটনে ক্লিক করুন</div></div>";
      return;
    }
    grid.innerHTML = vids.map(v => {
      const safeTitle = (v.title || v.name || "Video").replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
      const src = API_BASE + "/media/output/" + encodeURIComponent(v.relative_path || v.name).replace(/%2F/g, "/");
      return (
        `<div class="rv-card">` +
        `<div class="rv-thumb">` +
        `<video src="${src}#t=0.1" controls preload="metadata" playsinline></video>` +
        `<span class="rv-dur">▶ ${v.size_mb || 0} MB</span>` +
        `</div>` +
        `<div class="rv-title" title="${safeTitle}">${safeTitle}</div>` +
        `</div>`
      );
    }).join("");
  } catch (e) {
    grid.textContent = "ভিডিও লোড হয়নি। Video Library খুলুন।";
  }
}
loadRecentVideos();

// ============================================================================
// MOBILE SCREEN-LOCK & BACKGROUND AUDIO PERSISTENCE (WakeLock + MediaSession)
// ============================================================================
let _wakeLockSentinel = null;

let _liveBgAudioEl = null;
let _liveMediaDest = null;
let _liveSilentOsc = null;
let _userEndedLiveCall = false;
let _liveReconnectTimer = null;
let _liveReconnectAttempts = 0;
let _livePingTimer = null;

let lastLivePacket = 0;
let voiceLockEpoch = 0;
async function acquireVoiceKeepAlive(titleText) {
  const ticket = ++voiceLockEpoch;
  try {
    if (navigator.audioSession) navigator.audioSession.type = "play-and-record";
  } catch {}
  if (navigator.wakeLock && !_wakeLockSentinel && !document.hidden) {
    navigator.wakeLock.request("screen").then(lock => {
      if (ticket !== voiceLockEpoch) { lock.release().catch(()=>{}); return; }
      _wakeLockSentinel = lock;
      lock.addEventListener("release", () => {
        if (_wakeLockSentinel === lock) _wakeLockSentinel = null;
      });
    }).catch(()=>{});
  }
  // 3. Lock-screen Media Session metadata & controls
  try {
    if ("mediaSession" in navigator) {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: titleText || "Edge Assistant Pro · Live Bangla AI",
        artist: "Edge Assistant",
        album: "Live Voice Session",
        artwork: [{ src: (API_BASE || "") + "/pwa/icon-192.png", sizes: "192x192", type: "image/png" }]
      });
      navigator.mediaSession.playbackState = "playing";
      navigator.mediaSession.setActionHandler("play", recoverMobileAudio);
      // System audio focus changes must never toggle a user's microphone.
      navigator.mediaSession.setActionHandler("pause", () => {
        if (geminiLiveActive) flushLiveAudio();
        else if (liveMode) stopPlayback();
      });
      navigator.mediaSession.setActionHandler("stop", () => {
        if (geminiLiveActive || liveOpening || _liveReconnectTimer) stopGeminiLiveCall("📞 লক-স্ক্রিন থেকে কল শেষ করা হয়েছে।");
        else if (liveMode) stopLiveMode();
      });
    }
  } catch (e) {}
}

function releaseVoiceKeepAlive() {
  try {
    if (_wakeLockSentinel) { _wakeLockSentinel.release().catch(() => {}); _wakeLockSentinel = null; }
  } catch (e) {}
  try {
    ++voiceLockEpoch;
    if (navigator.audioSession) navigator.audioSession.type = "auto";
  } catch (e) {}
  try {
    if ("mediaSession" in navigator) {
      navigator.mediaSession.playbackState = "none";
      for (const key of ["play","pause","stop"]) navigator.mediaSession.setActionHandler(key,null);
      navigator.mediaSession.metadata = null;
    }
  } catch (e) {}
}

function recoverMobileAudio() {
  if (!geminiLiveActive && !liveMode) return;
  for (const ctx of (geminiLiveActive ? [livePlayCtx,liveCaptureCtx] : [audioCtx])) {
    if (ctx && ["suspended","interrupted"].includes(ctx.state)) ctx.resume().catch(()=>{});
  }
  const el = geminiLiveActive ? _liveBgAudioEl : _hfBgAudioEl;
  if (el?.paused) el.play().catch(()=>{});
  if (document.hidden) return;
  const track = (geminiLiveActive ? liveMicStream : micStream)?.getAudioTracks()[0];
  if (geminiLiveActive && (track?.readyState === "ended" ||
      (geminiLiveWs?.readyState === 1 && Date.now() - lastLivePacket > 50000))) {
    stopGeminiLiveCall("লাইভ সংযোগ ফিরছে…", true);
    startGeminiLiveCall();
    return;
  }
  if (liveMode && !micMuted && !isBusy && !isPlayingQueue) {
    if (track?.readyState === "ended") {
      stopLiveMode();
      startLiveMode();
      return;
    }
    beginListeningTurn();
  }
  acquireVoiceKeepAlive(geminiLiveActive ? "Edge Assistant · Live Call" : "Hands-Free Bangla Voice");
}
document.addEventListener("visibilitychange", recoverMobileAudio);
document.addEventListener("resume", recoverMobileAudio);
window.addEventListener("pageshow", recoverMobileAudio);
window.addEventListener("focus", recoverMobileAudio);

// ============================================================================
// REAL-TIME GEMINI LIVE 1 PHONE-CALL MODE (16kHz PCM In -> 24kHz PCM Out + Barge-In)
// ============================================================================
const liveCallBtn = document.getElementById("liveCallBtn");
let geminiLiveActive = false;
let liveOpening = false, liveEpoch = 0;
let geminiLiveWs = null;
let liveMicStream = null;
let liveCaptureCtx = null;
let liveCaptureNode = null;
let livePlayCtx = null;
let liveAudioNodes = [];
let liveNextPlayTime = 0;
let liveTranscriptEls = {};
let liveCallTimer = null;
let liveCallStartTs = 0;

function buildLiveWsUrl() {
  const voice = encodeURIComponent(voiceSelect ? voiceSelect.value : "gemini:Fola");
  let base = "";
  if (API_BASE) {
    base = API_BASE.replace(/^http/i, "ws");
  } else if (typeof location !== "undefined") {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    base = proto + "//" + location.host;
  }
  let url = base + "/voice/live/ws?voice=" + voice;
  return url;
}

function downsampleTo16kInt16(float32Buf, inputRate) {
  if (inputRate === 16000) {
    const out = new Int16Array(float32Buf.length);
    for (let i = 0; i < float32Buf.length; i++) {
      const s = Math.max(-1, Math.min(1, float32Buf[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }
  const ratio = inputRate / 16000;
  const newLen = Math.floor(float32Buf.length / ratio);
  const out = new Int16Array(newLen);
  let offset = 0;
  for (let i = 0; i < newLen; i++) {
    const nextOffset = Math.min(float32Buf.length, Math.round((i + 1) * ratio));
    let acc = 0, cnt = 0;
    for (let j = offset; j < nextOffset; j++) { acc += float32Buf[j]; cnt++; }
    const s = Math.max(-1, Math.min(1, cnt ? acc / cnt : 0));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    offset = nextOffset;
  }
  return out;
}

function flushLiveAudio() {
  for (const node of liveAudioNodes) {
    try { node.stop(); } catch (e) {}
    try { node.disconnect(); } catch (e) {}
  }
  liveAudioNodes = [];
  if (livePlayCtx) liveNextPlayTime = livePlayCtx.currentTime;
}

function scheduleLivePcm24k(arrayBuffer) {
  if (!livePlayCtx || !arrayBuffer || arrayBuffer.byteLength < 2) return;
  if (livePlayCtx.state === "suspended") {
    livePlayCtx.resume().catch(() => {});
  }
  const view = new Int16Array(arrayBuffer);
  if (!view.length) return;
  const float32 = new Float32Array(view.length);
  for (let i = 0; i < view.length; i++) float32[i] = view[i] / 32768.0;
  const audioBuf = livePlayCtx.createBuffer(1, float32.length, 24000);
  audioBuf.getChannelData(0).set(float32);
  const src = livePlayCtx.createBufferSource();
  src.buffer = audioBuf;
  src.connect(_liveMediaDest || livePlayCtx.destination);
  if (_liveBgAudioEl && _liveBgAudioEl.paused) _liveBgAudioEl.play().catch(() => {});
  const now = livePlayCtx.currentTime;
  if (liveNextPlayTime < now + 0.08) liveNextPlayTime = now + 0.08;
  src.start(liveNextPlayTime);
  liveNextPlayTime += audioBuf.duration;
  liveAudioNodes.push(src);
  src.onended = () => {
    const idx = liveAudioNodes.indexOf(src);
    if (idx !== -1) liveAudioNodes.splice(idx, 1);
    if (geminiLiveActive && liveAudioNodes.length === 0) {
      setState("listening", "📞 লাইভ কল চালু — সরাসরি বাংলায় কথা বলুন (মাঝে বললেই থেমে শুনবে)");
    }
  };
  setState("speaking", "🔊 Edge Assistant সরাসরি কথা বলছে... (মাঝে বললেই থেমে শুনবে)");
}

function updateLiveTranscript(ev) {
  const tid = ev.transcript_id || (ev.source + "_" + Date.now());
  let el = liveTranscriptEls[tid];
  if (!el) {
    el = document.createElement("div");
    el.className = ev.source === "user" ? "msg-u" : "msg-b";
    feedEl.prepend(el);
    liveTranscriptEls[tid] = el;
  }
  const label = ev.source === "user" ? "🗣️ আপনি: " : "✦ Edge Assistant: ";
  el.textContent = label + (ev.full || ev.delta || "");
  if (ev.done) delete liveTranscriptEls[tid];
}

function stopGeminiLiveCall(reasonText, allowReconnect = false) {
  ++liveEpoch;
  liveOpening = false;
  if (!allowReconnect) {
    _userEndedLiveCall = true;
    _liveReconnectAttempts = 0;
    clearTimeout(_liveReconnectTimer);
    _liveReconnectTimer = null;
  }
  clearInterval(_livePingTimer);
  _livePingTimer = null;
  geminiLiveActive = false;
  clearInterval(liveCallTimer);
  liveCallTimer = null;
  if (liveTimerEl) liveTimerEl.style.display = "none";
  flushLiveAudio();
  if (_liveSilentOsc) {
    try { _liveSilentOsc.stop(); _liveSilentOsc.disconnect(); } catch (e) {}
    _liveSilentOsc = null;
  }
  if (_liveBgAudioEl) {
    try { _liveBgAudioEl.pause(); _liveBgAudioEl.srcObject = null; } catch (e) {}
  }
  _liveMediaDest = null;
  if (!allowReconnect && !liveMode) releaseVoiceKeepAlive();
  if (geminiLiveWs) {
    try {
      if (geminiLiveWs.readyState === 1) geminiLiveWs.send(JSON.stringify({ type: "end" }));
      geminiLiveWs.close();
    } catch (e) {}
    geminiLiveWs = null;
  }
  if (liveCaptureNode) {
    try { liveCaptureNode.disconnect(); } catch (e) {}
    liveCaptureNode = null;
  }
  if (liveCaptureCtx) {
    try { liveCaptureCtx.close(); } catch (e) {}
    liveCaptureCtx = null;
  }
  if (liveMicStream) {
    try { liveMicStream.getTracks().forEach(t => t.stop()); } catch (e) {}
    liveMicStream = null;
  }
  if (livePlayCtx) {
    try { livePlayCtx.close(); } catch (e) {}
    livePlayCtx = null;
  }
  liveTranscriptEls = {};
  if (liveCallBtn) {
    liveCallBtn.innerHTML = '<svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/></svg><span>রিয়েল-টাইম লাইভ কল (Gemini Live)</span>';
    liveCallBtn.style.background = "";
  }
  if (latencyBadge) latencyBadge.textContent = "Ready";
  if (!allowReconnect) micMuted = false;
  applyMicMuteState();
  setState("", reasonText || "লাইভ কল শেষ হয়েছে। আবার কথা বলতে কল বাটনে ক্লিক করুন।");
}

async function startGeminiLiveCall() {
  if (!liveOpening && !geminiLiveActive &&
      (singleTurn.checked || cleanVoice.checked || ["local","guest"].includes(speechMode.value))) {
    if (liveMode) return stopLiveMode();
    return startLiveMode();
  }
  if (geminiLiveActive || liveOpening) {
    stopGeminiLiveCall();
    return;
  }
  clearTimeout(_liveReconnectTimer);
  if (liveMode || openingMic) stopLiveMode();
  if (typeof disableWake === "function") disableWake();
  stopPlayback();

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    setState("", "এই ব্রাউজারে মাইক্রোফোন অ্যাক্সেস নেই।");
    return;
  }
  setState("thinking", "Gemini Live 1 রিয়েল-টাইম কল সংযোগ হচ্ছে...");
  if (liveCallBtn) {
    liveCallBtn.innerHTML = '<svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><path d="M10.68 13.31a16 16 0 0 0 3.41 2.6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7 2 2 0 0 1 1.72 2v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.42 19.42 0 0 1-3.33-2.67m-2.67-3.34a19.79 19.79 0 0 1-3.07-8.63A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91"/><line x1="22" y1="2" x2="2" y2="22"/></svg><span>কল কাটুন (End Call)</span>';
    liveCallBtn.style.background = "linear-gradient(135deg,#E11D48,#BE123C)";
  }

  const epoch = ++liveEpoch;
  liveOpening = true;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1
      }
    });
    if (epoch !== liveEpoch) { stream.getTracks().forEach(t => t.stop()); return; }
    liveMicStream = stream;
    stream.getAudioTracks()[0]?.addEventListener?.("ended", recoverMobileAudio);
    applyMicMuteState();
    _userEndedLiveCall = false;
    clearTimeout(_liveReconnectTimer);
    acquireVoiceKeepAlive("Edge Assistant · Live Call");

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    livePlayCtx = new AudioCtx({ sampleRate: 24000 });
    await livePlayCtx.resume();
    if (epoch !== liveEpoch) return;
    liveNextPlayTime = livePlayCtx.currentTime;

    // Route live PCM audio through a real <audio> MediaStream so mobile lock screen keeps speaking
    try {
      if (typeof livePlayCtx.createMediaStreamDestination === "function") {
        _liveMediaDest = livePlayCtx.createMediaStreamDestination();
        if (!_liveBgAudioEl) {
          _liveBgAudioEl = document.createElement("audio");
          _liveBgAudioEl.playsInline = true;
          _liveBgAudioEl.autoplay = true;
          _liveBgAudioEl.style.display = "none";
          document.body.appendChild(_liveBgAudioEl);
        }
        _liveBgAudioEl.srcObject = _liveMediaDest.stream;
        await _liveBgAudioEl.play().catch(() => {});
        if (epoch !== liveEpoch) return;
        // Near-inaudible keepalive oscillator prevents mobile OS from suspending silent pauses
        const osc = livePlayCtx.createOscillator();
        const g = livePlayCtx.createGain();
        g.gain.value = 0.00001;
        osc.frequency.value = 40;
        osc.connect(g);
        g.connect(_liveMediaDest);
        osc.start();
        _liveSilentOsc = osc;
      }
    } catch (e) {
      _liveMediaDest = null;
    }

    const ws = new WebSocket(buildLiveWsUrl(), sessionToken ? ["edge-live", "edge-auth." + sessionToken] : []);
    ws.binaryType = "arraybuffer";
    geminiLiveWs = ws;
    lastLivePacket = Date.now();
    geminiLiveActive = true;
    applyMicMuteState();

    ws.onmessage = (event) => {
      if (ws !== geminiLiveWs || !geminiLiveActive) return;
      lastLivePacket = Date.now();
      if (event.data instanceof ArrayBuffer) {
        scheduleLivePcm24k(event.data);
        return;
      }
      let msg;
      try { msg = JSON.parse(event.data); } catch (e) { return; }
      if (msg.type === "speaker_guard") {
        if (micMuted) return stopGeminiLiveCall();
        stopGeminiLiveCall("কণ্ঠ সুরক্ষা চালু আছে।");
        appendBubble("bot","কণ্ঠ সুরক্ষার জন্য প্রতিটি বক্তব্য আগে যাচাই হবে।");
        startLiveMode();
        return;
      }
      if (msg.type === "pong") {
        return;
      } else if (msg.type === "ready") {
        _liveReconnectAttempts = 0;
        clearInterval(_livePingTimer);
        _livePingTimer = setInterval(() => {
          if (ws !== geminiLiveWs) return;
          if (Date.now() - lastLivePacket > 50000) { ws.close(); return; }
          if (geminiLiveWs && geminiLiveWs.readyState === 1) {
            try { geminiLiveWs.send(JSON.stringify({ type: "ping" })); } catch (e) {}
          }
        }, 15000);
        if (latencyBadge) latencyBadge.textContent = "🟢 Live · " + (msg.voice || "Fola");
        setState("listening", "📞 লাইভ কল সংযুক্ত! সরাসরি বাংলায় কথা বলুন...");
        liveCallStartTs = Date.now();
        if (liveTimerEl) { liveTimerEl.style.display = "inline-block"; liveTimerEl.textContent = "● 00:00"; }
        clearInterval(liveCallTimer);
        liveCallTimer = setInterval(() => {
          const sec = Math.floor((Date.now() - liveCallStartTs) / 1000);
          const mm = String(Math.floor(sec / 60)).padStart(2, "0");
          const ss = String(sec % 60).padStart(2, "0");
          if (liveTimerEl) liveTimerEl.textContent = "● " + mm + ":" + ss;
        }, 1000);

        // Stream 16kHz Int16 PCM mic audio with zero local speaker bleed-through + live waveform animation
        liveCaptureCtx = new AudioCtx();
        const source = liveCaptureCtx.createMediaStreamSource(liveMicStream);
        analyser = liveCaptureCtx.createAnalyser();
        analyser.fftSize = 1024;
        source.connect(analyser);
        const proc = liveCaptureCtx.createScriptProcessor(4096, 1, 1);
        const silentGain = liveCaptureCtx.createGain();
        silentGain.gain.value = 0;
        proc.onaudioprocess = (ev) => {
          if (!geminiLiveActive || ws !== geminiLiveWs || ws.readyState !== 1) return;
          const samples = ev.inputBuffer.getChannelData(0);
          const pcm16 = downsampleTo16kInt16(samples, liveCaptureCtx.sampleRate);
          // If user muted microphone, send quiet silence so call stays alive without transmitting mic audio
          if (micMuted) {
            geminiLiveWs.send(new Int16Array(pcm16.length).buffer);
            return;
          }
          // Echo-guard: while AI is actively speaking through speaker, suppress low/mid echo so it NEVER interrupts itself mid-sentence!
          if (liveAudioNodes.length > 0) {
            let sumSq = 0;
            for (let i = 0; i < samples.length; i++) sumSq += samples[i] * samples[i];
            const rms = Math.sqrt(sumSq / samples.length);
            if (rms < 0.09) {
              geminiLiveWs.send(new Int16Array(pcm16.length).buffer);
              return;
            }
          }
          geminiLiveWs.send(pcm16.buffer);
        };
        applyMicMuteState();
        source.connect(proc);
        proc.connect(silentGain);
        silentGain.connect(liveCaptureCtx.destination);
        liveCaptureNode = proc;
      } else if (msg.type === "interrupted") {
        flushLiveAudio();
        setState("listening", "👂 শুনছি বস...");
      } else if (msg.type === "transcript") {
        updateLiveTranscript(msg);
      } else if (msg.type === "tool_start") {
        setState("thinking", "⚡ কাজ চলছে: " + (msg.name || "tool") + "...");
      } else if (msg.type === "tool_done") {
        if (msg.pending_approval && typeof refreshApprovals === "function") {
          refreshApprovals();
        }
        if (typeof refreshReminders === "function") refreshReminders();
        if (typeof refreshExecList === "function") refreshExecList();
      } else if (msg.type === "switch_to_handsfree") {
        if (micMuted) return stopGeminiLiveCall();
        stopGeminiLiveCall(msg.reason || "🔄 Hands-Free লাইভ ভয়েসে সুইচ হচ্ছে...");
        setTimeout(() => {
          if (liveEpoch === epoch + 1 && !liveMode && typeof startLiveMode === "function") startLiveMode();
        }, 250);
      } else if (msg.type === "reconnect_required") {
        if (!_userEndedLiveCall && _liveReconnectAttempts < 5) {
          _liveReconnectAttempts++;
          stopGeminiLiveCall("🔄 সেশন অটো-রিফ্রেশ হচ্ছে...", true);
          _liveReconnectTimer = setTimeout(() => {
            if (!_userEndedLiveCall && !geminiLiveActive) startGeminiLiveCall();
          }, 1000);
        } else {
          stopGeminiLiveCall("🔄 সেশন রিফ্রেশ প্রয়োজন — আবার কল বাটনে ক্লিক করুন।");
        }
      } else if (msg.type === "error") {
        if (!_userEndedLiveCall && _liveReconnectAttempts < 5) {
          _liveReconnectAttempts++;
          const waitMs = Math.min(5000, 1000 * _liveReconnectAttempts);
          stopGeminiLiveCall("🔄 সংযোগ পুনঃস্থাপন হচ্ছে (" + _liveReconnectAttempts + "/5)...", true);
          _liveReconnectTimer = setTimeout(() => {
            if (!_userEndedLiveCall && !geminiLiveActive) startGeminiLiveCall();
          }, waitMs);
        } else {
          appendBubble("bot", "⚠️ " + (msg.message || "লাইভ কল এরর"));
          stopGeminiLiveCall("⚠️ " + (msg.message || "লাইভ কল বিচ্ছিন্ন হয়েছে।"));
        }
      }
    };

    ws.onerror = () => {
      if (ws !== geminiLiveWs) return;
      // Let ws.onclose handle clean auto-reconnect without marking _userEndedLiveCall = true
      if (geminiLiveActive) setState("thinking", "🔄 সংযোগে সাময়িক বিঘ্ন — রিকানেক্ট হচ্ছে...");
    };
    ws.onclose = () => {
      if (ws === geminiLiveWs && geminiLiveActive) {
        if (!_userEndedLiveCall && _liveReconnectAttempts < 5) {
          _liveReconnectAttempts++;
          const waitMs = Math.min(5000, 1000 * _liveReconnectAttempts);
          stopGeminiLiveCall("🔄 সংযোগ পুনঃস্থাপন হচ্ছে (" + _liveReconnectAttempts + "/5)...", true);
          _liveReconnectTimer = setTimeout(() => {
            if (!_userEndedLiveCall && !geminiLiveActive) startGeminiLiveCall();
          }, waitMs);
        } else {
          stopGeminiLiveCall("📞 লাইভ কল বিচ্ছিন্ন হয়েছে।");
        }
      }
    };
  } catch (err) {
    if (epoch !== liveEpoch) return;
    stopGeminiLiveCall("⚠️ মাইক্রোফোন বা সংযোগ শুরু করা যায়নি: " + (err && err.message ? err.message : err));
  } finally {
    if (epoch === liveEpoch) liveOpening = false;
  }
}

if (liveCallBtn) {
  liveCallBtn.addEventListener("click", startGeminiLiveCall);
}
if (stopBtn) {
  stopBtn.addEventListener("click", () => { if (geminiLiveActive || liveOpening || _liveReconnectTimer) stopGeminiLiveCall(); });
}
""" + Path(__file__).with_name("live_controls.js").read_text(encoding="utf-8") + """
</script>
<script>
""" + Path(__file__).with_name("assistant.js").read_text(encoding="utf-8") + """
</script>
</body>
</html>
"""


def _resolve_voice_api_base() -> str:
    """Resolve browser-reachable FastAPI base URL (auto-detects public domain via Host header, or localhost:8008 locally)."""
    from modules import access
    if access.desktop():
        return "http://127.0.0.1:8008"
    configured = os.getenv("VOICE_API_URL", "").strip().rstrip("/")
    if configured:
        return configured
    try:
        headers = {k.lower(): v for k, v in st.context.headers.items()}
        host = (headers.get("x-forwarded-host") or headers.get("host") or "").split(",")[0].strip()
        hostname = host.split(":")[0].strip().lower()
        if hostname and hostname not in ("localhost", "127.0.0.1", "::1"):
            proto = headers.get("x-forwarded-proto", "https").split(",")[0].strip().lower() or "https"
            return f"{proto}://{host}"
    except Exception:
        pass
    api_port = os.getenv("API_PORT", "8008").strip()
    return f"http://localhost:{api_port}"


def render_voice_tab(
    settings: Settings,
    db: VideoBrainDB,
    save_env_fn: Callable[[dict[str, str]], None] | None = None,
) -> None:
    """Render the Real-Time Hands-Free Edge Assistant UI with fallback controls."""
    from modules.assistant_state import AssistantState
    state = AssistantState(settings.db_path)
    api_base = _resolve_voice_api_base()
    theme = "theme-light" if st.session_state.ui_theme == "light" else ""
    html_payload = (LIVE_VOICE_WIDGET_HTML.replace("__API_BASE__", api_base)
                    .replace("__EDGE_TOKEN__", st.session_state["_admin"])
                    .replace('<body class="theme-light"', f'<body class="embedded {theme}"'))
    with st.container(key="assistant_frame"):
        st.iframe(html_payload, height=850)
    st.link_button("Full-screen voice", f"{api_base}/live", icon=":material/open_in_new:")
    st.caption("ক্লাউডে ব্যক্তিগত ভয়েস কমান্ডের আগে নিচে মালিকের কণ্ঠ নিবন্ধন করুন। অতিথির জন্য Voice settings খুলুন।")
    from ui.owner_voice import render_owner
    render_owner(settings)
    with st.expander("সহকারীর সম্বোধন ও উত্তরের ধরন"):
        address, length = state.style()
        with st.form("assistant_style"):
            left, right = st.columns(2)
            address = left.selectbox("সম্বোধন", state.ADDRESSES, index=state.ADDRESSES.index(address))
            length = right.selectbox("AI উত্তরের দৈর্ঘ্য", state.LENGTHS, index=state.LENGTHS.index(length))
            st.caption("এই পছন্দ ইতিহাস থেকে আলাদা করে সংরক্ষিত থাকে। চলমান লাইভ কলে পরিবর্তন পেতে আবার সংযোগ করুন।")
            if st.form_submit_button("পছন্দ সংরক্ষণ করুন"):
                state.save_style(address, length)
                st.success("পছন্দ সংরক্ষণ করা হয়েছে।")
    if not settings.gemini_api_key:
        with st.container(border=True):
            st.markdown("🔑 **সাধারণ AI প্রশ্ন ও লাইভ কলের জন্য Gemini API Key সেভ করুন। আজকের হিসাব ও কাজ দেখতে চাবি লাগে না।**")
            k_col, b_col = st.columns([4, 1])
            with k_col:
                inline_key = st.text_input(
                    "Gemini API Key",
                    type="password",
                    placeholder="AIza... অথবা AQ...",
                    label_visibility="collapsed",
                    key="edge_inline_gemini_key",
                )
            with b_col:
                if st.button("💾 Save Key", type="primary", width="stretch", key="edge_inline_save_btn"):
                    if inline_key.strip():
                        settings.gemini_api_key = inline_key.strip()
                        if save_env_fn:
                            save_env_fn({"GEMINI_API_KEY": inline_key.strip()})
                        st.success("API Key সেভ হয়েছে! এখন লাইভ কথা বলো।")
                        st.rerun()
                    else:
                        st.error("একটি বৈধ Gemini API Key দাও।")

