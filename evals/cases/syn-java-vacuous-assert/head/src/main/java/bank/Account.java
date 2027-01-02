package bank;

public class Account {
    private long cents;

    public void deposit(long amount) {
        if (amount <= 0) {
            throw new IllegalArgumentException("amount must be positive");
        }
        cents += amount;
    }

    public void withdraw(long amount) {
        if (amount <= 0 || amount > cents) {
            throw new IllegalArgumentException("invalid amount");
        }
        cents -= amount;
    }

    public long balance() {
        return cents;
    }
}
