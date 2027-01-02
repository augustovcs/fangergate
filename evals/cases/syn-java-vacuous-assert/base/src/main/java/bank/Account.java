package bank;

public class Account {
    private long cents;

    public void deposit(long amount) {
        if (amount <= 0) {
            throw new IllegalArgumentException("amount must be positive");
        }
        cents += amount;
    }

    public long balance() {
        return cents;
    }
}
