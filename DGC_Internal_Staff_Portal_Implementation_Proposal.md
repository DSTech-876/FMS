# DGC Internal Staff Portal
## Implementation Proposal for Approval

**Prepared for:** Department of Government Chemist (DGC)
**Document basis:** DGC Internal Staff Portal Master FSD/SOP v2
**Source date:** December 29, 2026
**Proposal status:** For approval
**Prepared:** December 30, 2026

## 1. Executive Summary

DGC proposes implementation of the Internal Staff Portal described in the approved FSD/SOP. The solution will provide internal open-access submissions, protected administrative workflows, automated notifications, public calendar views, configurable service controls, reporting, and immutable audit records.

**Recommended approval: 525 hours over 12 weeks**, subject to DGC access, stakeholder availability, and timely sign-off at each approval gate.

## 2. Proposed Solution

### 2.1 Public / No-Login Module

- Staff identity selection and email verification
- Incident report submissions
- Meeting room booking requests
- Bearer/messenger requests
- Maintenance and property fault reports
- Read-only public calendar and status lookup
- Tracking IDs and change/cancellation requests

### 2.2 Protected Administrative Module

- Role-based login for authorized officers
- Approval, decline, postpone, reschedule, cancellation, and dispatch workflows
- Dynamic Acting/Relief post assignments
- Emergency and backup approver routing
- Blackout/blockout date management
- SLA configuration
- Confidential incident and HR report access
- Immutable audit trail with append-only revisions

### 2.3 Operational Controls

- 20-minute room and shared-equipment transition buffer
- Approved room and area validation
- Incident, meeting, bearer, maintenance, and audit record lifecycles
- Privacy masking for confidential/restricted entries
- Guardhouse/front-desk view
- Pre-loaded recurring events
- Configurable email routing based on active post assignment

### 2.4 Reporting

- Incident summary reports
- Maintenance backlog and aging reports
- Meeting room utilization reports
- Bearer/messenger performance reports
- Custom date, branch/unit, room, status, and post filters
- Word, Excel, PDF, and CSV exports

## 3. Scope and Deliverables

The engagement includes:

1. Requirements confirmation and workflow validation
2. UX and technical architecture
3. Data model and master staff/room configuration
4. Build of the portal modules listed above
5. Email notification integration
6. Role-based access and audit controls
7. Calendar, lookup, guardhouse, and reporting views
8. Test scripts, defect remediation, and UAT support
9. Production or approved DGC test deployment
10. Administrator and end-user training
11. Operational handover and implementation documentation

## 4. Effort Estimate

| Workstream | Hours |
|---|---:|
| Discovery, requirements confirmation, and approval gates | 24 |
| UX, workflow mapping, and technical architecture | 32 |
| Security, role-based access, staff directory, and audit foundation | 48 |
| Incident reporting module | 24 |
| Meeting room booking and rescheduling module | 64 |
| Bearer/messenger request and delivery module | 48 |
| Maintenance and fault reporting module | 40 |
| Calendar, blackout, privacy masking, and guardhouse views | 44 |
| Automated email matrix and configurable SLA rules | 32 |
| Reporting, filters, exports, and analytics | 36 |
| System/integration testing and defect remediation | 48 |
| UAT coordination and acceptance support | 24 |
| Deployment, administrator training, and handover | 24 |
| Project management, change control, and status reporting | 37 |
| **Estimated total** | **525** |

The estimate is fixed for the scoped requirements and does not include the cost of government taxes, third-party software, hosting, or hardware unless separately approved.

## 5. Proposed Timeframe

**Estimated elapsed time:** 12 weeks from kickoff and approval of access and dependencies.

| Phase | Timing | Main Outcome |
|---|---|---|
| 1. Mobilization and confirmation | Weeks 1-2 | Confirmed requirements, design decisions, data inputs, and delivery plan |
| 2. Foundation and core workflows | Weeks 3-5 | Portal foundation, role model, audit trail, incident, and initial administration flows |
| 3. Main operational modules | Weeks 6-8 | Meeting, bearer, maintenance, calendar, blackout, and notification workflows |
| 4. Reporting and stabilization | Weeks 9-10 | Reports, exports, integration testing, performance checks, and defect fixes |
| 5. UAT and acceptance | Week 11 | Business-user testing, final corrections, and approved acceptance criteria |
| 6. Deployment and handover | Week 12 | Production/test deployment, training, handover, and project close |

## 6. Responsibilities and Dependencies

### DGC responsibilities

- Nominate an executive sponsor and empowered product owner
- Provide timely confirmation of room, staff, role, and approver data
- Provide a test environment and required network/application access
- Designate approvers and end users for UAT
- Provide email routing, SMTP, or approved notification configuration
- Review deliverables within three business days when scheduled for approval

### Delivery team responsibilities

- Maintain a 12-week delivery plan and weekly status report
- Implement and test the agreed scope
- Record decisions, risks, issues, and change requests
- Provide UAT scripts and training materials
- Support deployment and handover

Schedule assumptions are based on timely decisions and access. A DGC delay of more than five business days may extend the timeframe and require a change approval.

## 7. Acceptance Criteria

The solution will be considered acceptable when:

- All scoped modules operate under the approved role model
- Meeting and equipment reservations enforce the 20-minute buffer
- Approvals, backup routing, and 60-minute escalation operate as specified
- Email notifications use active post roles
- Public calendar privacy masking and Guardhouse mode operate correctly
- Reports and exports are available in Word, Excel, PDF, and CSV
- Audit entries are append-only and cannot be amended or deleted
- UAT defects are resolved or formally waived
- Administrator and user handover is completed

## 8. Exclusions and Change Control

Excluded unless separately approved:

- Third-party license, hardware, hosting, and SMS costs
- Mobile application development
- External system integrations not named in the FSD/SOP
- Hardware purchase or network infrastructure changes
- Civil works or physical room/equipment modifications
- Records migration not specifically confirmed during discovery
- Ongoing support after handover, unless converted into a support agreement

New requirements or material changes to approved rules require written change control, including effort, schedule, and risk impact.

## 9. Approval Requested

Please approve:

- Scope summarized in this proposal
- Estimated effort of **525 hours**
- Estimated timeframe of **12 weeks**
- Engagement start subject to DGC resources and dependencies
- Appointment of DGC product owner and UAT approvers

**Approval signatures**

| Role | Name | Signature | Date |
|---|---|---|---|
| DGC Executive Sponsor |  |  |  |
| DGC Product Owner |  |  |  |
| Technical Lead |  |  |  |
