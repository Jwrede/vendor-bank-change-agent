using vbc as db from '../db/schema';

// OData V4 service at /odata/v4/bankchange. The ERP owns the controls; the agent cannot change a
// bank account, whatever it reads in a mail:
//   BankChangeAgent : read the supplier directory (no bank data, no phone numbers) and the bank
//                     table; submit a bank change request. The ERP runs its checks, stores the
//                     findings and sets a payment block on the supplier.
//   APClerk         : read everything; record the result of the call-back. The ERP sets the number
//                     to call from the supplier master data, not from the mail.
//   APApprover      : read everything; approve or reject a request. Approval needs a confirmed
//                     call-back by a different person (four-eyes) and writes the change log.
@requires: 'authenticated-user'
service BankChangeService @(path: '/odata/v4/bankchange') {

  @readonly @restrict: [{ grant: 'READ', to: ['BankChangeAgent', 'APClerk', 'APApprover'] }]
  entity SupplierDirectory as projection on db.Suppliers {
    ID, name, country, mailDomains, bankName, lastBankChange, paymentBlock
  };

  @readonly @restrict: [{ grant: 'READ', to: ['APClerk', 'APApprover'] }]
  @cds.redirection.target
  entity Suppliers as projection on db.Suppliers;

  @readonly @restrict: [{ grant: 'READ', to: ['BankChangeAgent', 'APClerk', 'APApprover'] }]
  entity Banks as projection on db.Banks;

  @readonly @restrict: [
    { grant: 'READ', to: 'BankChangeAgent', where: 'createdBy = $user' },
    { grant: ['READ', 'recordCallback'], to: 'APClerk' },
    { grant: ['READ', 'decide'], to: 'APApprover' }
  ]
  entity BankChangeRequests as projection on db.BankChangeRequests actions {
    action recordCallback(result : String, note : String) returns BankChangeRequests;
    action decide(decision : String, note : String) returns BankChangeRequests;
  };

  @readonly @restrict: [{ grant: 'READ', to: ['APClerk', 'APApprover'] }]
  entity BankChangeLog as projection on db.BankChangeLog;

  @(requires: 'BankChangeAgent')
  action submitRequest(supplier : String, messageId : String, receivedAt : DateTime, fromAddress : String,
                       replyTo : String, authResults : String, newIban : String, newBic : String,
                       accountHolder : String, mailPhone : String, agentRisk : String,
                       agentReasons : String) returns BankChangeRequests;

}
