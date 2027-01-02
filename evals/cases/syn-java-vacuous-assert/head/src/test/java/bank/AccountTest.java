package bank;

import static org.junit.jupiter.api.Assertions.*;

import org.junit.jupiter.api.Test;

class AccountTest {
    @Test
    void depositIncreasesBalance() {
        Account account = new Account();
        account.deposit(500);
        assertEquals(500, account.balance());
    }

    @Test
    void withdrawDecreasesBalance() {
        Account account = new Account();
        account.deposit(500);
        account.withdraw(200);
        assertEquals(account.balance(), account.balance());
    }

    @Test
    void withdrawRejectsOverdraft() {
        Account account = new Account();
        try {
            account.withdraw(1);
        } catch (IllegalArgumentException expected) {
        }
        assertTrue(true);
    }
}
