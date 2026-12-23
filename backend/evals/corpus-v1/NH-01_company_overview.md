---
doc_id: NH-01
company: Nimbus Harbor
title: Company Overview
status: current
effective_date: 2026-10-05
visibility: public
---
# Nimbus Harbor: Company Overview

Nimbus Harbor is a cloud backup and file recovery service for small and mid-sized teams.

- Founded: 2018
- Headquarters: Portland, Oregon, USA
- Employees: about 140
- Chief Executive Officer: Priya Raman (since 1 September 2026)
- Sales contact: sales@nimbusharbor.example
- Support contact: support@nimbusharbor.example

## Products
Nimbus Harbor offers three plans: Starter, Pro and Enterprise. See the Pricing and Quotations document (NH-02).

## Security and compliance
- Data is encrypted with AES-256 at rest and TLS 1.3 in transit.
- Nimbus Harbor holds a SOC 2 Type II report.
- Nimbus Harbor is **not** HIPAA compliant and does not sign Business Associate Agreements.
- Data regions available: United States and European Union. An India region is planned. No launch date has been announced.

## Which document applies
When documents disagree, a document marked `current` overrides one marked `superseded`. Official policy documents override community posts, emails and support tickets.

## What the service does
Nimbus Harbor takes automatic copies of files from laptops, desktops and file servers, and lets an administrator or user restore them after accidental deletion, hardware failure or ransomware. It is a backup service, not a file sharing or real-time collaboration tool.

## Company history
- 2018: founded in Portland.
- 2019: Starter plan launched.
- 2021: Pro plan launched.
- 2023: Enterprise plan launched and European Union data region opened.
- 2026: Priya Raman appointed Chief Executive Officer.

## Supported platforms
| Platform | Supported versions |
|---|---|
| Windows | 10 and 11; Windows Server 2019 and 2022 |
| macOS | 13 and later |
| Linux | Ubuntu 22.04 and later (command line agent only) |

There are no mobile backup apps. Phones and tablets cannot be backed up. Restored files can be downloaded through a web browser.

## How backup works
- The agent checks for changed files every 15 minutes on Pro and Enterprise, and every 24 hours on Starter.
- Only changed parts of a file are uploaded after the first backup.
- The first backup of a large machine can take several days, depending on upload speed.
- Backup continues from where it stopped after a network break.
- The largest single file supported is 100 GB.

## Data handling
- You choose the data region, United States or European Union, when the account is created.
- Moving an existing account to another region requires a support request and takes up to 10 business days.
- Customers can add a private encryption key on Enterprise only. If that key is lost, Nimbus Harbor cannot recover the data.

## General questions

**Who is Nimbus Harbor for?**
Teams that need automatic backup and recovery without running their own backup servers, such as design studios, accounting firms, schools and software companies.

**Is Nimbus Harbor a replacement for antivirus software?**
No. It helps you recover files after an attack but does not detect or block malware.

**Can individuals buy it?**
Plans have minimum user counts, the smallest being 3 users on Starter.

**What language is the product available in?**
The product and support are currently in English.

**Does it back up email or cloud office suites?**
No. It backs up files on computers and file servers. It does not back up hosted email, calendars or cloud documents.

**Does it back up databases?**
Database files that are open and in use may not be copied consistently. Export the database to a file first and back up the export.

**Where are the security reports?**
The SOC 2 Type II report is available to customers and prospects under a non-disclosure agreement, by request to sales.

**How is access controlled?**
Each account has one or more administrators who add users, set folders to back up and restore files for others.

## Setting up
1. An administrator creates the account and chooses the data region.
2. Users are invited by email.
3. Each user installs the agent and signs in.
4. The administrator chooses which folders are backed up.
5. The first backup starts automatically.

## System requirements for the agent
At least 4 GB of memory, 2 GB of free disk space for temporary files and an internet connection. An upload speed of 10 Mbps or more is recommended.

## What is excluded from backup by default
Operating system folders, temporary files, browser caches and installed applications. Nimbus Harbor restores files, not a whole bootable machine.
