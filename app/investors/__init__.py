"""Investor accounts (Phase 1, 2026-12-10): registration, questionnaire, matching and the admin investor database.

Investors are stored in their own tables (investor_accounts and related), with their own session cookie and
dependency. They are never rows in `users`, so staff authorisation code cannot see or act on them.
"""
