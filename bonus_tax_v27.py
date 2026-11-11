"""Conditional dividend-income coefficients; no shares, cash or ledger posting.

Inputs are per ORIGINAL share. Nominal value is a supplied source observation,
never a default. This arithmetic does not certify its event-time applicability.
Only domestic individuals' unrestricted, publicly acquired A shares are in scope.
"""
from decimal import Decimal, InvalidOperation

from holding_tax_v20 import regime_for

SCOPE = 'DOMESTIC_INDIVIDUAL_PUBLIC_UNRESTRICTED_A'


def decimal_or_unknown(value):
    if value is None:
        return None
    if isinstance(value, (bool, float)):
        raise ValueError('Use exact decimal literals, not booleans or floats')
    try:
        result = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError('Invalid income input') from exc
    if not result.is_finite() or result < 0:
        raise ValueError('Nonfinite or negative income input')
    return result


def dividend_components(*, cash, bonus, nominal_cny, transfer, transfer_tax,
                        record_date, investor_scope=SCOPE):
    """Keep known components when an unknown prevents computing the full base.

    SHARE_PREMIUM_EXEMPT requires event-specific evidence of premium origin.
    OTHER_OR_UNKNOWN never silently inherits that exemption. Coefficients remain
    unrounded; account allocation, future new-share tax age and debits are absent.
    """
    if investor_scope != SCOPE:
        raise ValueError('Investor/share-class scope unsupported')
    if transfer_tax not in ('SHARE_PREMIUM_EXEMPT', 'OTHER_OR_UNKNOWN'):
        raise ValueError('Unsupported capital-transfer tax evidence')
    cash, bonus, nominal, transfer = map(decimal_or_unknown, (cash, bonus, nominal_cny, transfer))
    if nominal is not None and nominal == 0:
        raise ValueError('Nominal value must be positive')
    regime = regime_for(record_date)
    bonus_income = (Decimal(0) if bonus == 0 else
                    bonus * nominal if bonus is not None and nominal is not None else None)
    known = cash + bonus_income if cash is not None and bonus_income is not None else None
    transfer_income = (Decimal(0) if transfer is not None and
                       (transfer == 0 or transfer_tax == 'SHARE_PREMIUM_EXEMPT') else None)
    complete = known + transfer_income if known is not None and transfer_income is not None else None
    upfront = Decimal('.05') if regime == 'legacy' else Decimal(0)
    rates = {'SHORT': Decimal('.20'), 'MEDIUM': Decimal('.10'),
             'LONG': Decimal('.05') if regime == 'legacy' else Decimal(0)}
    def product(value, rate):
        return None if value is None else str(value * rate)
    return dict(
        interpretation='CONDITIONAL_COEFFICIENTS_NOT_SETTLEMENT', investor_scope=investor_scope,
        bonus_income_cny_per_old_share=None if bonus_income is None else str(bonus_income),
        cash_bonus_income_cny_per_old_share=None if known is None else str(known),
        transfer_income_cny_per_old_share=None if transfer_income is None else str(transfer_income),
        full_income_cny_per_old_share=None if complete is None else str(complete),
        upfront_rate=str(upfront),
        cash_bonus_upfront_tax_cny_per_old_share=product(known, upfront),
        cash_after_cash_bonus_upfront_per_old_share=(
            None if known is None else str(cash - known * upfront)),
        full_upfront_tax_cny_per_old_share=product(complete, upfront),
        by_holding_tier={tier: dict(total_rate=str(rate),
            cash_bonus_final_tax_cny_per_old_share=product(known, rate),
            cash_bonus_supplement_cny_per_old_share=product(known, rate - upfront),
            full_final_tax_cny_per_old_share=product(complete, rate)) for tier, rate in rates.items()},
        future_new_share_acquisition_date=None, event_time_nominal_certified=False,
        account_allocation_verified=False, actual_broker_tax_debit_verified=False,
        books_posted=False, settlement_pass=False)
