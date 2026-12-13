/* Second Story Homes demo: affordability maths, a line-for-line port of logic/affordability.py.
   tests/test_demo_maths.py runs this file under Node and checks it against the Python on a grid of inputs. */
(function (root) {
  function monthlyRepayment(principal, ratePct, years) {
    if (principal <= 0) return 0;
    const n = years * 12, r = ratePct / 100 / 12;
    return r === 0 ? principal / n : principal * r / (1 - Math.pow(1 + r, -n));
  }
  function principalForRepayment(repayment, ratePct, years) {
    if (repayment <= 0) return 0;
    const n = years * 12, r = ratePct / 100 / 12;
    return r === 0 ? repayment * n : repayment * (1 - Math.pow(1 + r, -n)) / r;
  }
  function transferDuty(price, A) {
    let duty = 0;
    for (const [threshold, base, rate] of A.duty) if (price > threshold) duty = base + rate * (price - threshold);
    return Math.round(duty * 100) / 100;
  }
  function maxPrice(b, A) {
    return principalForRepayment(A.maxShare * b.income - b.extras, b.rate, b.term) + b.deposit;
  }
  function verdict(share, A) {
    if (share === null) return 'unknown';
    return share <= A.comfortable ? 'comfortable' : share <= A.maxShare ? 'stretch' : 'over';
  }
  function assess(price, b, A) {
    if (price === null || !(price >= A.minPrice && price <= A.maxPrice)) return { known: false, verdict: 'unknown' };
    const loan = Math.max(0, price - b.deposit);
    const repay = monthlyRepayment(loan, b.rate, b.term);
    const total = repay + b.extras;
    const share = b.income > 0 ? total / b.income : null;
    const maxPrincipal = b.income > 0 ? principalForRepayment(A.maxShare * b.income - b.extras, b.rate, b.term) : 0;
    const duty = transferDuty(price, A);
    return {
      known: true, loan, repayment: repay, monthlyTotal: total, share, verdict: verdict(share, A),
      incomeNeeded: total / A.maxShare, depositGap: Math.max(0, loan - maxPrincipal), transferDuty: duty,
      upfrontCash: Math.min(b.deposit, price) + duty, totalInterest: repay * b.term * 12 - loan,
    };
  }
  const api = { monthlyRepayment, principalForRepayment, transferDuty, maxPrice, verdict, assess };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.SSMaths = api;
})(this);
