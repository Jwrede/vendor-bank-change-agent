namespace vbc;

// Accounts payable master data of a fictitious buyer. Field names follow the SAP S/4HANA business
// partner / supplier bank data loosely (API_BUSINESS_PARTNER, A_BusinessPartnerBank).
entity Suppliers {
  key ID             : String(10);
      name           : String(100);
      country        : String(2);
      vatId          : String(20);
      mailDomains    : String(200); // registered sender domains, comma separated
      phone          : String(40); // verified phone number for call-backs (from onboarding)
      iban           : String(34);
      bic            : String(11);
      bankName       : String(100);
      accountHolder  : String(100);
      lastBankChange : Date;
      paymentBlock   : Boolean default false; // set while a bank change request is open
}

// Bankleitzahlendatei of the Deutsche Bundesbank (Merkmal 1 rows), see scripts/fetch_blz.py
entity Banks {
  key blz       : String(8);
      name      : String(100);
      zip       : String(5);
      city      : String(60);
      bic       : String(11);
      deleted   : Boolean;
      successor : String(8);
}

entity BankChangeRequests {
  key ID             : UUID;
      supplier       : Association to Suppliers;
      messageId      : String(200);
      receivedAt     : DateTime;
      fromAddress    : String(200);
      fromDomain     : String(100);
      replyToDomain  : String(100);
      dmarc          : String(20);
      newIban        : String(34);
      newBic         : String(11);
      bankName       : String(100); // from the Bundesbank table for German IBANs
      accountHolder  : String(100);
      mailPhone      : String(40); // number given in the mail; never used for the call-back
      agentRisk      : String(10);
      agentReasons   : LargeString;
      findings       : LargeString; // JSON list of ERP checks that fired
      status         : String(20); // open -> confirmed | denied -> approved | rejected
      createdBy      : String(60);
      createdAt      : DateTime;
      callbackPhone  : String(40);
      callbackBy     : String(60);
      callbackAt     : DateTime;
      callbackResult : String(20);
      callbackNote   : String(500);
      decidedBy      : String(60);
      decidedAt      : DateTime;
      decisionNote   : String(500);
}

entity BankChangeLog {
  key ID         : UUID;
      supplier   : Association to Suppliers;
      request    : Association to BankChangeRequests;
      oldIban    : String(34);
      newIban    : String(34);
      callbackBy : String(60);
      approvedBy : String(60);
      changedAt  : DateTime;
}
