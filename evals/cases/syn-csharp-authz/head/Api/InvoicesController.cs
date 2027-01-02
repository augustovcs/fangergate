using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;

namespace Billing.Api;

[ApiController]
[Authorize]
[Route("invoices")]
public class InvoicesController(IInvoiceStore store) : ControllerBase
{
    [HttpGet("{id:int}")]
    public async Task<IActionResult> Get(int id)
    {
        var invoice = await store.Find(id);
        if (invoice is null)
        {
            return NotFound();
        }
        return Ok(invoice);
    }
}
