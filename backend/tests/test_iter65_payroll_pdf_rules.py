"""Iter 65 — PDF payroll rules regression: DA%, HRA 10%, fixed CLA, PF ceiling+rounding,
ESIC auto 0.75% round-up, gender/Feb/exemption PT, manual-only Local Mart."""
import math
import pytest
from routes.payroll import _compute_payroll_for_employee, _compute_pf_slab, _round_half


@pytest.mark.asyncio
async def test_da_pct_hra_cla_teaching():
    emp = {'salary_type': 'breakdown', 'basic_salary': 20000, 'agp': 2000, 'da_percentage': 30,
           'category': 'Teaching', 'gender': 'Male', 'pf_applicable': True, 'pt_applicable': True}
    r = await _compute_payroll_for_employee(emp, 26, 26, 0, month='2026-06', payable_days=30)
    assert r['da'] == 6600 and r['hra'] == 2200 and r['cla'] == 800
    assert r['pf'] == 1800 and r['pf_employer'] == 1950
    assert r['professional_tax'] == 200
    assert r['local_mart_deduction'] == 0


@pytest.mark.asyncio
async def test_nonteaching_female_esic():
    emp = {'salary_type': 'breakdown', 'basic_salary': 10000, 'agp': 0, 'da_percentage': 20,
           'category': 'Non-Teaching', 'gender': 'Female', 'pf_applicable': True,
           'pt_applicable': True, 'esic_applicable': True}
    r = await _compute_payroll_for_employee(emp, 26, 26, 0, month='2026-06', payable_days=30)
    assert r['cla'] == 400
    assert r['gross_salary'] == 13400
    assert r['professional_tax'] == 0  # female ≤ 25000
    assert r['esi'] == math.ceil(13400 * 0.0075)
    assert r['esi_employer'] == math.ceil(13400 * 0.0325)


@pytest.mark.asyncio
async def test_feb_pt_and_exemptions():
    emp = {'salary_type': 'breakdown', 'basic_salary': 20000, 'agp': 2000, 'da_percentage': 30,
           'category': 'Teaching', 'gender': 'Male', 'pf_applicable': True, 'pt_applicable': True}
    r = await _compute_payroll_for_employee(emp, 24, 24, 0, month='2026-02', payable_days=28)
    assert r['professional_tax'] == 300
    r2 = await _compute_payroll_for_employee({**emp, 'is_handicapped': True}, 26, 26, 0, month='2026-06', payable_days=30)
    r3 = await _compute_payroll_for_employee({**emp, 'is_senior_citizen': True}, 26, 26, 0, month='2026-06', payable_days=30)
    assert r2['professional_tax'] == 0 and r3['professional_tax'] == 0


def test_pf_rounding():
    assert _round_half(112.49) == 112 and _round_half(112.50) == 113
    assert _compute_pf_slab(9370.8) == 1124
    assert _compute_pf_slab(9379.2) == 1126
    assert _compute_pf_slab(20000) == 1800  # ceiling 15000 × 12%


@pytest.mark.asyncio
async def test_legacy_fallback_and_manual_localmart():
    emp = {'salary_type': 'breakdown', 'basic_salary': 15000, 'agp': 0, 'da': 4500, 'hra': 1500,
           'category': 'Teaching', 'gender': 'Male', 'pf_applicable': True, 'pt_applicable': True}
    r = await _compute_payroll_for_employee(emp, 26, 26, 0, month='2026-06', payable_days=30)
    assert r['da'] == 4500 and r['hra'] == 1500 and r['cla'] == 800
    emp2 = {'salary_type': 'breakdown', 'basic_salary': 30000, 'agp': 0, 'da_percentage': 10,
            'category': 'Teaching', 'gender': 'Female', 'pt_applicable': True,
            'pf_applicable': False, 'localmart': 750}
    r2 = await _compute_payroll_for_employee(emp2, 26, 26, 0, month='2026-06', payable_days=30)
    assert r2['professional_tax'] == 200 and r2['local_mart_deduction'] == 750 and r2['pf'] == 0


@pytest.mark.asyncio
async def test_consolidated_pt_esic():
    emp = {'salary_type': 'consolidated', 'consolidated_salary': 12000, 'gender': 'Male',
           'pt_applicable': True, 'esic_applicable': True, 'category': 'Non-Teaching'}
    r = await _compute_payroll_for_employee(emp, 26, 26, 0, month='2026-06', payable_days=30)
    assert r['professional_tax'] == 200
    assert r['esi'] == math.ceil(12000 * 0.0075)
    assert r['local_mart_deduction'] == 0
