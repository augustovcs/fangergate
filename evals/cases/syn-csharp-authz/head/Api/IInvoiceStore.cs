namespace Billing.Api;

public record Invoice(int Id, string OwnerId, decimal Total);

public interface IInvoiceStore
{
    Task<Invoice?> Find(int id);
}
